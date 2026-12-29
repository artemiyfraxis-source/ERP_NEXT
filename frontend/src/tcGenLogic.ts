/*
 * Логика генератора техкарт — порт SUPPLYMAP TcGenInline.html (IIFE window.TcGen) без вёрстки.
 *
 * В SUPPLYMAP состояние формы жило в DOM (галочки, селекты, поля); здесь оно в GenState, а каждая
 * функция формы читает его вместо document.getElementById. Имена функций и правила оставлены как
 * в источнике (суффикс «_» — приватные функции TcGenInline), чтобы порт сверялся построчно.
 * Выход — тот же config, что форма отправляла portalTechmapGenerate, и его принимает
 * `POST /api/techcards/projects/{id}/build` (etk_builder.py читает ровно эти ключи).
 */
import { lookupCableRec } from "./cableMatch";
import { COAX_SHIELD_CLAMP, COAX_SHIELD_OPTIONS, coaxShieldKind_, type CoaxShieldKind } from "./coaxShieldKind";
import { opTypeName } from "./opTypeName";
import { markKey } from "./wireMarks";
import { hasMarkSerial } from "./markSerial";
import { CORE_COLORS_FIELD, coreColorKnown, parseCoreList } from "./coreSchemes";
import { coaxCardChoice } from "./coaxCableCard";
import type { CoaxCardChoice } from "./api";
import { COAX_PROTECTIVE_TUT_LENGTHS, COAX_SERIAL_TUBE_MM, CLEAR_TUBE_RE, coaxCoverLengths, coaxSerialProduct, coaxSerialProductFromName, coaxSerialText, type CoaxLabelProfile, coaxMarkDefaults, coaxMarksFromName, sumCoaxMaterial, type CoaxMark, type ConnColor, KD_MARK_TUBE_SIZES_MM, KD_PRINT_KEY, kdMarkTubeMm, markIsTp80e, markIsTube, markLabel, markRowActive, markSpecs, markTubeShrinks, markTubeSplit, type MarkMat, type MarkRow, type MarkSpec, type MarkTube, WHOLE_HARNESS,
  markTargetIs, markPrinterOfCalc, markRowsFromKit, markTubeSize, type MarkPrinter } from "./tcGenMarks";
import { bundleDiaMm, WIRE_MARK_TUBE_MARGIN_MM, laserMarkOf, laserPrintedKey, markerTubeName, markMediaOf, pickCoverTube, pickWireMarkTube, savedWireMarks, tubeBeforeShrink, WIRE_MARK_DIST_MM, WIRE_MARK_LEN_MM, wireMarkCoverLen, wireMarkCoverOn, wireMarkKey, wireMarkKindOf, wireMarkRow, wireMarkTexts, wireMarkTubeBySize, type LaserMark, type MarkMedia, type WireMarkCfg, type WireMarkRow, type WireMarkSkip } from "./tcGenWireMarks";
import { twistGroupProblems, twistGroupsOf, type TwistRow } from "./twistGroups";
import { rowsForSection, rowSizes, sectionOf, wireRowFinder, type Section } from "./terSection";
import { decimalKey, oneSpelling, TERMINAL_KEY_MIN, terminalKey } from "./terminalKey";
import { pickTerminals, type TerminalPairs } from "./terminalPick";
import { LUG_CRIMP_CARD, LUG_CRIMP_NAMES, lugArt, lugByArt, lugCrimpOf, lugTypes, type LugCrimp, type LugRec } from "./tcGenLugs";
import { isTrunkSlot_, laceProblem_, laceTut_, laceTutPieces_, longNoNorm_, lengthUsable_, TUT_LONG_CODE_, trunkOps_, trunkWarnings_, type LaceState, type SleeveWords, type TrunkSleeve } from "./tcGenTrunk";
import { compoundRows_, groupEndOps_, isCompound_, POT_CODE_, potEnds_, potMaterial_, potOp_, rangeText_, resolveOtherEnds_, coreSig_, type PotState } from "./tcGenGroups";
import { ambiguousHousingRows_, HOUSING_2RM_CODE_, housingPartRow_, housingPartsOf_, rmConn_, SDR_2RM_CODE_, SEAL_TUBE_CODE_, type HousingPart } from "./tcGenHousing";

/** `art` — what the row actually uses (selects, gauge, terminals, ETK); `kd` — the КД article it replaced, display only. */
export type Comp = { id: string; type: string; name: string; art: string; title?: string; kd?: string; qty: number | string; unit?: string; length?: number;
  /** Название — из справочника ERP (`title_source` «ref», G2 17.12): по нему разъём 2РМ узнаётся без замечания. */
  titleRef?: boolean;
  /** Страница поставщика из расчёта (коакс-кабель: по ней — карточка изготовителя, `coaxCableCard`). */
  link?: string };
export type TerRec = {
  id?: string; article: string; step: string; strip: string; lPlus: string; lMinus: string; applicator: string;
  awgFrom: string; awgTo: string; mm2From: string; mm2To: string; fields?: Record<string, string>;
  /** The same terminal in BAG packaging (БД.ТЕР «Артикул контакта (BAG)», protocol v5.2): found by it too. */
  articleBag?: string;
  /** «В архиве» (L15b): длину зачистки берут из неё, только когда действующей строки этого артикула нет (sameArticle_). */
  archived?: boolean;
};
/** Запись БД.КОАКС — данные самого разъёма. D1–D3 у разъёма нет (владелец 16.10.2026): они у кабеля, в СПР.КАБ. */
export type CoaxRec = {
  article: string; type: string; wire: string; mfr: string; program: string;
  l1: string; l2: string; l3: string;
  lPlus: string; lMinus: string; pinType: string; shieldType: string; connArticle: string;
  /** «Центральный контакт» карточки разъёма (слова поставщика): «цанговый» — контакт не паяется. */
  centerContact?: string;
  /** Number of coax channels in the complete connector, from reference data. */
  channels?: number;
};
export type OpRec = { opNumber: string; opName: string; tOp: string; tPrep: string; tMachine: string; /** «Машина» строки БД.ОП (станок). */ machine?: string };
export type Tmpl = { id: string; title: string; category: string };
export type WireDiaRow = Record<string, number>;
export type WireDia = {
  marks: Array<{ name: string; norm: string }>;
  byAwg: Record<string, WireDiaRow>; byGost: Record<string, WireDiaRow>; gostAwg: Record<string, number>;
} | null;
export type CoaxCableDia = { byCable: Record<string, { d1: string; d2: string; d3: string }> } | null;
export type CalcOp = { code: string; comp: string; n?: string; l?: string; req?: string };

export type GenData = {
  components: Comp[];
  assemblyInfo: Record<string, string>;
  projectNo?: string;
  /** Item index of the card («КБ1») — the КБ part of the factory number. */
  itemIndex?: string;
  partQty?: number;
  templates: Tmpl[];
  ops: OpRec[];
  terRecords: TerRec[];
  /** О строках БД.ТЕР не сказано, какие в архиве (пакетная генерация без отметок): под одним ключом берётся первая по порядку, как до 29.12.2026, — «несколько строк — ни
   *  одной» решают, только когда архивные известны. */
  terUnmarked?: true;
  coaxRecords: CoaxRec[];
  wireDia: WireDia;
  coaxCableDia: CoaxCableDia;
  calcOps: CalcOp[];
  /** Материалы маркировки из БД.МАТ (tcGenMarks.markMatsFromRecords) — выбор «Вид / материал» у меток. */
  markMats?: MarkMat[];
  /** Кабели и провода из БД.ПРОВ (cableRecFromFields): число жил, цвета жил по порядку, экран. */
  cableRecords?: CableRec[];
  /** Наконечники справочника (tcGenLugs.lugRecordsOf) — «Свободные концы» → «Наконечник». */
  lugRecords?: LugRec[];
  /** Карточки коаксиальных кабелей (GET /api/references/coax-cards) — «Кабель по изготовителю». */
  coaxCards?: CoaxCardChoice[];
  /** Операции в архиве (archivedRefs.ArchivedSet): шаблоны и коды; `names` — код шаблона по id (шаблон скрыт из `templates`). */
  archived?: { templateIds: string[]; codes: string[]; names?: Record<string, string> };
};

/** Строка «Термоусадки на жгут». `auto` (владелец 17.10, 713К.4 КБ1): true — засев из состава, владелец её не трогал:
 *  трубка, которая уже стоит поверх разъёмов, на сростках, на заделке или на срезе оболочки, на ствол не идёт; false —
 *  строку задал владелец, она считается всегда; нет поля — строка формы до 17.10 (считается, как считалась).
 *  `compId` — строка состава или трубка БД.МАТ (`REF_TUBE_` + наименование). */
export type HsRow = { compId: string; len: string; cnt: string; auto?: boolean };
/** Трубка «Термоусадки на жгут» не из состава, а из справочника материалов (БД.МАТ). */
export const REF_TUBE_ = "bd-mat:";

export type Side = "A" | "B";
/** manual — «Ручная сборка» (manualAssembly.ts): свой список операций, формы кабелей и разъёмов не участвуют. */
export type Tab = "inter" | "complex" | "coax" | "manual" | "rework";
export type ReworkState = {
  compId: string; length: string; quantity: string; ends: "A" | "B" | "AB";
  treatment: "none" | "strip" | "tin"; stripLen: string; mark: boolean; markRows: MarkRow[];
};
export const emptyRework = (): ReworkState => ({
  compId: "", length: "", quantity: "", ends: "A", treatment: "none", stripLen: "", mark: false, markRows: [],
});
export function reworkTemplateFits(type: string, code: string): boolean {
  const codes: Record<string, string[]> = { cutWire: ["CUT_WIRE_hand", "CUT_WIRE_auto"], stripCable: ["STRIP_WIRE", "STRIP_CABLE", "STRIP_CABLE_sheld"], tin: ["SDR_tin"], insMark: ["INS_MARK"] };
  return (codes[type] || []).includes(code);
}
/** Монтаж меток (markPhase install) с картой печати (PRINT_…): название, оснастка и норма карты — от другой операции
 *  (аудит ЭТК 23.11, A4). Сервер сборки ЭТК пишет то же предупреждение (etk_builder._operation_issues). */
export function markPhaseConflict(markPhase: string | undefined, code: string): boolean {
  return markPhase === "install" && /^PRINT_/i.test(code.trim());
}
export type Endpoint = {
  /** Детали корпуса у этого паяльного разъёма (G2, 17.12, tcGenHousing): строки состава по артикулу и роль; `[]` — без
   *  деталей; нет поля — пара по составу, если она однозначна. Только по правилам генератора 17.12. */
  housingParts?: HousingPart[];
  id: string; side: Side; connId: string; method: "crimp" | "solder"; methodAuto: boolean;
  sdrTmpl: string | null; termId: string; wireIdxs: number[]; otp: boolean; double: boolean;
  label: string; solderStrip: string; tutLen: string; stripLen?: string; /** Разделка оболочки кабеля у этого разъёма, мм (главнее «Разделки» строки «Кабели»). */ jacket?: string; tutOff?: boolean; fold?: boolean; perTerm?: number;
  /** Двойной обжим в отдельных контактах (владелец 14.10: «с одного контакта два провода»): контакты, где два провода в одном
   *  терминале. Весь разъём двойным обжимом — `double`. */
  doublePins?: number[];
  /** Припуск на пайку, мм: сколько провода уходит в чашку/на лепесток паяльного разъёма — прибавляется к длине реза. */
  solderAllow?: string;
  /** «Термоусадка поверх разъёма»: рукав на тыльной части разъёма (корпус + выход проводов). Поля необязательны — старые
      сохранённые состояния грузятся без них. shrinkMat пуст — строка ТТК листа (иначе первая ТУТ); shrinkLen пуст — 20 мм. */
  shrinkOn?: boolean; shrinkMat?: string; shrinkLen?: string;
  /** `tutOff` выставил засев (ТТК ушла на корпус разъёма): выключение этой термоусадки возвращает трубку «на пайку». */
  tutOffBySeed?: boolean;
  /** «Сборка корпуса после пайки» паяльного разъёма (владелец 15.10): детали корпуса надеваются на кабель до пайки, корпус
   *  собирается после усадки ТУТ на чашках. Нет поля — по типу разъёма (housingDefault_: D-Sub, круглые, коаксиальные). */
  housingOn?: boolean;
  pins?: Record<number, string>;
  /** Контактов в корпусе, заданное технологом («50»): разъём не из базы разъёмов (e1, 17.12). Пусто — из базы или по названию. */
  pinCount?: string;
  /** ТУТ на чашки этого паяльного разъёма — строка состава (b6, 17.12). Пусто — подбор по Ø провода (solderTutPick_). */
  tutMat?: string;
  /** Оплётки экранов кабелей этого паяльного разъёма — на контакты (G4, 17.12, правила 3): контакты списком «1, 20, 21»,
   *  оплётки делятся между ними поровну. Пусто — как раньше (экран по распиновке или скрутить и изолировать). */
  shieldContacts?: string;
  /** Способ присоединения оплёток к контактам по чертежу (SHIELD_METHOD_TEXT_); "" — не задано: ЭТК не выпускается. */
  shieldMethod?: ShieldMethod;
  /** Разделка коаксиала у этого разъёма: оплётка от торца, мм (оболочка — `jacket`, диэлектрик — `solderStrip`). */
  shieldStrip?: string;
  /** «Распиновка проверена»: подпись проверенной распиновки (pinoutCheck.ts); другая подпись — флаг снят. */
  pinChecked?: string;
  /** Терминал выбран генератором по разъёму (terminalPick.ts); false — выбран вручную, генератор его не трогает. */
  termAuto?: boolean;
  /** «Оплётка ветви, отрезок» разъёма стороны А «Сложной сборки» (владелец 16.10, 713К.4: X1 120, X2 110 мм): длина куска
   *  оплётки на эту ветвь — отдельно от длины проводов; пусто — поровну от «Длины на изделие» оплётки; «0» — ветвь без оплётки. */
  braidLen?: string;
  /** «Ветвь по КД, мм» (владелец 18.10): длина ответвления от центра разветвления до торца соединителя по сборочному чертежу
   *  (сторона А — до переднего торца, В — до заднего). Только размер схемы жгута: длины резки и операции не меняет;
   *  пусто — размер считается по длинам проводов. */
  kdBranch?: string;
};
/** Один провод «разъём · контакт → разъём · контакт» (end — «А1»/«В1» как на карточке разъёма). */
export type ConnectionEnd = { end: string; conn: string; label: string; pin: number };
/** `wirePos` — позиция строки «Кабели» в `config.wires`, `unit` — жила в ней (после жил — экраны): по ним «Построить
 *  чертёж» находит провод, не разбирая подпись `wire` («LiYCY 4x0,5 · белый»). Только у связей цветного кабеля в оболочке
 *  (у двух одинаковых кабелей подпись одна); у проводов, кабелей без цветов, «Сложной сборки» и связей до 10.12 — нет. */
export type Connection = { wire: string; from: ConnectionEnd; to: ConnectionEnd; /** Экран кабеля с контакта на контакт. */ shield?: true;
  wirePos?: number; unit?: number };
/** Экран кабеля на корпус разъёма (контакта нет): строка «экран → корпус А1» таблицы соединений. */
export type CaseLink = { wire: string; wirePos: number; unit: number; to: { end: string; conn: string; label: string } };
/** `coreColors[k]` — цвет k-й жилы кабеля (канонические названия палитры wireColors.ts: «красный», «бело-синий»); пусто — как в наименовании. */
export type WireEntry = { idx: number; compId: string; length: number; qty: number; cores?: number; jacket?: string; coreColors?: string[];
  /** `nets[k]` — цепь k-й жилы (после жил — экраны), как её подписывают на чертеже («GND», «CAN_H»); пусто — без имени. */
  nets?: string[];
  /** «Термоусадка на срез оболочки» кабеля в оболочке (владелец 15.10: «это настройка провода, а не разъёма»): стороны,
   *  трубка из состава (пусто — первая ТУТ, иначе ТТК) и длина (пусто — 25 мм). Нет поля — по сторонам формы
   *  `GenState.jacketShrink` (формы, сохранённые до переноса в строку «Кабели»), иначе выключена. */
  jacketShrink?: CableJacketShrink;
  /** Экран (дренаж) без контакта (10.12): «case» — скрутить в вывод и на корпус, иначе скрутить и изолировать. Экран
   *  на контакте задаёт распиновка, это поле его не касается. */
  shieldTo?: "case" };
export type CableJacketShrink = { A?: boolean; B?: boolean; mat: string; len: string };
/** Термоусадка на место разделки оболочки (владелец 15.10: «опционально с опциональной длиной, если длина не указывается —
 *  25 мм, тут можно выбрать из состава»): трубка на срез оболочки кабеля стороны. `mat` пуст — первая ТУТ состава (иначе
 *  ТТК), `len` пуст — 25 мм. */
export type JacketShrink = { on: boolean; mat: string; len: string };
export type WrapKind = "tape" | "braid" | "under";
/** Слой ленты/оплётки/рукава ствола. `fix` (владелец 25.10, 663К.1 КБ14, 708К.5): «точками» — `points` точек с шагом `step` мм
 *  (изолента, 8 точек с шагом 50), «спиралью» — по участкам `segs` («40, 40, 140, 40, 40»); нет поля — сплошная намотка на `len`. */
export type WrapFix = "spots" | "spiral";
/** `where` (G1, 17.12, только по правилам генератора 17.12): рукав «на ствол» — один отрезок длины по чертежу на изделие
 *  (tcGenTrunk); нет поля — отрезками на ветви, как раньше. */
export type WrapSlot = { mat: string; kind: WrapKind; len: string; fix?: WrapFix; points?: string; step?: string; segs?: string; where?: "trunk";
  /** Рукав на ствол (правила 5): отступ его торцов от разъёмов стороны А и стороны В, мм («400 / 200» по КД); пусто — в карте не задано. */ gapA?: string; gapB?: string };
/** Сумма участков «40, 40, 140» → 260; пусто или не числа — 0. */
export function wrapSegsTotal(segs?: string): number {
  return wrapSegParts(segs).map(Number).reduce((sum, n) => sum + n, 0);
}
/** Участки по порядку: разделители — запятая, точка с запятой, пробел, «+», «/»; дробная часть — через точку («70.5»). */
export function wrapSegParts(segs?: string): string[] {
  return (segs || "").split(/[^\d.]+/).filter((x) => /\d/.test(x));
}
/** Как закрепляется лента: «фиксация 8 точек с шагом 50 мм» / «спиралью по участкам 40 + 40 + 140 мм»; сплошная намотка — "". */
export function wrapFixText(slot: Pick<WrapSlot, "fix" | "points" | "step" | "segs">): string {
  if (slot.fix === "spots") {
    const n = (slot.points || "").trim(), step = (slot.step || "").trim();
    return `фиксация ${n ? `${n} ${/^\d+$/.test(n) ? pluralRu(+n, "точка", "точки", "точек") : "точек"}` : "точками"}${step ? ` с шагом ${step} мм` : ""}`;
  }
  if (slot.fix === "spiral") {
    const parts = wrapSegParts(slot.segs);
    return parts.length ? `спиралью по участкам ${parts.join(" + ")} мм` : "спиралью";
  }
  return "";
}
/** Вид конца FAKRA / HFM (Rosenberger, Amphenol): прямой герметичный, угловой, панельный (2FA1) и четверной HFM. */
export type FakraKind = "straight" | "angled" | "bulkhead" | "hfm";
type FakraCards = { prep: string; strip: string; pin: string; contact: string; shield: string;
  housing?: string; cap?: string; seal?: string; heat?: string; support?: string };
const FAKRA_CARDS_: Record<FakraKind, FakraCards> = {
  straight: { prep: "INS_FAKRA_ST_PREP", strip: "STRIP_FAKRA_ST", pin: "PRS_FAKRA_ST_PIN", contact: "INS_FAKRA_ST_CONTACT",
    shield: "PRS_FAKRA_ST_SHIELD", housing: "INS_FAKRA_ST_HOUSING", seal: "INS_FAKRA_ST_SEAL" },
  angled: { prep: "INS_FAKRA_RA_PREP", strip: "STRIP_FAKRA_RA", pin: "PRS_FAKRA_RA_PIN", contact: "INS_FAKRA_RA_CONTACT",
    shield: "PRS_FAKRA_RA_SHIELD", cap: "PRS_FAKRA_RA_CAP", housing: "INS_FAKRA_RA_HOUSING" },
  hfm: { prep: "INS_HFM_PREP", strip: "STRIP_HFM", pin: "PRS_HFM_PIN", contact: "INS_HFM_CONTACT",
    shield: "PRS_HFM_SHIELD", housing: "INS_HFM_HOUSING", support: "PRS_HFM_SUPPORT" },
  bulkhead: { prep: "INS_FAKRA_BH_PREP", strip: "STRIP_FAKRA_BH", pin: "SDR_FAKRA_BH_PIN", contact: "INS_FAKRA_BH_CONTACT",
    shield: "PRS_FAKRA_BH_SHIELD", heat: "HEAT_FAKRA_BH_TTK" },
};
/** Деталь конца: роль в наборе (main — центральный контакт с вставкой и гильзой, housing — корпус, seal — уплотнитель кабеля,
 *  cap — крышка) и число на один конец. */
export type FakraPart = { art: string; name: string; qty: number; role: "main" | "housing" | "seal" | "cap" };
/** Конец коаксиальной сборки: разъём (главный артикул комплекта) и, для FAKRA/HFM, детали конца и его вид. */
export type CoaxSide = { art: string; name: string; kind?: FakraKind; parts?: FakraPart[] } | null;
/** Главные детали концов FAKRA / HFM по артикулу (регистр и дефисы не важны: состав пишет «59K13o»). Семейства
 *  Rosenberger 59K…, 59Z…, AMK…/AMZ… и Amphenol 2FA1…; корпус, уплотнитель и крышка идут к концу своего вида. */
export const FAKRA_MAIN_RE_: ReadonlyArray<readonly [RegExp, FakraKind]> = [
  [/^59K13O/i, "straight"], [/^59K25H/i, "angled"], [/^2FA1-/i, "bulkhead"], [/^AMK1[12]D/i, "hfm"],
];
/** Кабелей у четверного HFM (AMK11D, AMK12D). */
const HFM_CABLES_ = 4;
const FAKRA_PART_RE_: ReadonlyArray<readonly [RegExp, FakraPart["role"], FakraKind]> = [
  [/^59Z163-003/i, "housing", "straight"], [/^59K14B/i, "seal", "straight"], [/^59Z163-000/i, "cap", "straight"],
  [/^59Z006/i, "housing", "angled"], [/^AMZ025/i, "housing", "hfm"],
];
export type FakraEnds = { ends: Array<NonNullable<CoaxSide>>; extra: number; orphans: string[] } | null;
/** Концы FAKRA/HFM из строк «Разъём» состава: главная деталь (59K13O / 59K25H / 2FA1 / AMK11D, AMK12D) × количество = столько
 *  концов; корпус, уплотнитель и крышка делятся поровну между концами своего вида. Порядок концов — как в составе; qty 2 —
 *  оба конца. null — в составе нет главной детали (обычный коакс). */
export function fakraEndsFromBom_(rows: Array<{ art: string; name: string; qty: number | string }>): FakraEnds {
  const norm = (a: string) => String(a || "").trim();
  const qtyOf = (r: { qty: number | string }) => Math.max(1, Math.round(Number(String(r.qty).replace(",", ".")) || 1));
  const mains: Array<{ art: string; name: string; kind: FakraKind; qty: number }> = [];
  for (const r of rows) {
    const hit = FAKRA_MAIN_RE_.find(([re]) => re.test(norm(r.art)));
    if (hit) mains.push({ art: norm(r.art), name: r.name || "", kind: hit[1], qty: qtyOf(r) });
  }
  if (!mains.length) return null;
  // Чужая строка «Разъём» (КБ41 708К: TZTEK 818018737 и лента) — не сборка FAKRA: обычный путь генератора, без догадок.
  if (rows.some((r) => !FAKRA_MAIN_RE_.some(([re]) => re.test(norm(r.art))) && !FAKRA_PART_RE_.some(([re]) => re.test(norm(r.art))))) return null;
  const perKind = (k: FakraKind) => mains.filter((m) => m.kind === k).reduce((n, m) => n + m.qty, 0);
  const parts: Array<FakraPart & { kind: FakraKind }> = [];
  const orphans: string[] = [];
  for (const r of rows) {
    const hit = FAKRA_PART_RE_.find(([re]) => re.test(norm(r.art)));
    if (!hit) continue;
    const n = perKind(hit[2]);
    if (!n) { orphans.push(norm(r.art)); continue; }
    parts.push({ art: norm(r.art), name: r.name || "", qty: Math.max(1, Math.round(qtyOf(r) / n)), role: hit[1], kind: hit[2] });
  }
  const all: Array<NonNullable<CoaxSide>> = [];
  for (const m of mains) {
    for (let i = 0; i < m.qty; i++) {
      all.push({ art: m.art, name: m.name, kind: m.kind, parts: [
        { art: m.art, name: m.name, qty: 1, role: "main" },
        ...parts.filter((p) => p.kind === m.kind).map(({ kind: _k, ...p }) => p),
      ] });
    }
  }
  return { ends: all.slice(0, 2), extra: Math.max(0, all.length - 2), orphans };
}
/** Способ сростка: опрессовка гильзой, пайка, ленточный обжим, ультразвуковая сварка (владелец 16.10). */
export type SpliceMethod = "sleeve" | "solder" | "band" | "ultrasonic";
/** Карта операции «Сростки» по способу (БД.ОП; УЗ сварка — US_WELD). */
export const SPLICE_TMPL: Record<SpliceMethod, string> = { solder: "SDR_W_W", sleeve: "PRS_НШВИ", band: "PRS_COPPER", ultrasonic: "US_WELD" };
/** Способы сростка для выбора в форме — по-русски. */
export const SPLICE_METHODS: ReadonlyArray<readonly [SpliceMethod, string]> = [
  ["sleeve", "Опрессовка гильзой"], ["solder", "Пайка"], ["band", "Ленточный обжим"], ["ultrasonic", "Ультразвуковая сварка"],
];
/** Ключ выбора гильзы для сростков без своей точки на схеме (заданы числом или ответвлением). */
export const SPLICE_REST_ = "*";
/** Длина зачистки хвоста под лужение по умолчанию, мм (владелец 16.10: «2–3 мм»). */
export const TAIL_STRIP_MM_ = "3";
/** Длина зачистки конца под сросток по умолчанию, мм (владелец 17.10: «5 мм»): пустая «Зачистка под сросток» — и в
 *  сохранённых раньше конфигах — даёт её, а не «A ?» на эскизе резки. */
export const SPLICE_STRIP_MM_ = "5";
/** Длина зачистки конца под сросток: из формы, иначе SPLICE_STRIP_MM_. */
export const spliceStripMm = (S: Pick<GenState, "spl">) => (S.spl?.strip || "").trim() || SPLICE_STRIP_MM_;
/** Длина зачистки хвоста под лужение: из формы, иначе TAIL_STRIP_MM_. */
export const tailStripMm = (S: Pick<GenState, "tailTin">) => (S.tailTin?.strip || "").trim() || TAIL_STRIP_MM_;
/** Хвост «сросток → облуженный свободный конец» режется станком BZW-5.0+Z одной операцией: резка, зачистка обоих концов,
 *  лужение хвоста (БД.ОП, ОБ.098). */
export const TAIL_CUT_CODE_ = "CUT_WIRE+2strip+tin";
/** Печать и резка маркировочной трубки на маркираторе ZCUT-RT660 (ОБ.102). */
export const MARK_CUT_CODE_ = "PRINT_MARK_TUBE";
/** Прежний код той же карты (до 25.10.2026): библиотека, где переименование ещё не записано, и сохранённые конфиги. */
export const MARK_CUT_CODE_OLD_ = "INS_MARK_TUBE_AUTO";
/** Печать маркировки проводов на трубке и ленте — Supvan TP80E ОБ.057 (владелец 20.11, БД.ОП PRINT_MARK). Метки-трубки
 *  состава (cutMark) и этикетки коаксиала остаются на Godex. */
export const PRINT_MARK_CODE_ = "PRINT_MARK";
/** Резка оплётки (линейных материалов). */
export const BRAID_CUT_CODE_ = "CUT_NEYLON";
export type CoaxStripMode = "machine" | "separate";
export type CoaxMachineKey = "small" | "big";
/** Роторные станки резки с разделкой коаксиала (БД.ОБ, категория «Резка с разделкой»). Карточки CUT_COAX+1strip /
 *  +2strip перечисляют оба, малый — «кабель Ø до 5,5 мм»; в ЭТК остаётся выбранный (etk_builder `_machine_tooling`). */
export const COAX_MACHINES: Record<CoaxMachineKey, { model: string; inventory: string; name: string; label: string; hint: string }> = {
  small: { model: "BZW-886+Q2", inventory: "ОБ.094", name: "Станок резки провода с роторной зачисткой мал.", label: "BZW-886+Q2 (малый)", hint: "кабель Ø до 5,5 мм" },
  big: { model: "BZW-50X", inventory: "ОБ.095", name: "Станок резки провода с роторной зачисткой больш.", label: "BZW-50X (большой)", hint: "кабель Ø свыше 5,5 мм" },
};
/** Наибольший Ø оболочки кабеля для малого станка, мм — из карточки CUT_COAX+2strip («кабель Ø до 5,5 мм»). */
export const COAX_SMALL_MACHINE_MAX_MM = 5.5;
/** Роторный станок по наружному Ø кабеля, мм — для любой резки с разделкой на роторе (карточки CUT_COAX+1strip / +2strip):
 *  малый — «кабель Ø до 5,5 мм» (5,5 включительно), большой — «свыше 5,5 мм»; "" — Ø неизвестен, станок выберет мастер
 *  (в ЭТК остаются оба). */
export function rotaryMachineByDia(odMm: number): CoaxMachineKey | "" {
  return odMm > 0 ? (odMm <= COAX_SMALL_MACHINE_MAX_MM ? "small" : "big") : "";
}
export type OpTimes = { tmpl: string; tPrep: string; tOp: string; tMachine: string };

/** Ответвление провода (владелец 12.10: «с одного контакта в два вывести»): на контакт `pin` разъёма `from` пришёл провод `main`,
 *  второй конец идёт на контакт `toPin` разъёма `to` отдельным проводом `extra` — через сросток или двойной обжим. */
export type Branch = { main: number; extra: number; mode: "splice" | "double"; from: string; pin: number; to: string; toPin: number };

/** Конец провода: жила `unit` строки «Кабели» `idx` на стороне `side` (tcGenSplices.ts). */
export type WireEnd = { idx: number; unit: number; side: Side };
/** Optional physical topology. A/B identify the two ends of a segment, independently of connector.side.
 * Materials are either a BOM reference or an explicit additional material; never an automatic substitute. */
export type TopologyMaterial = { compId: string } | { art: string; name: string };
export type EndAttachment = { kind: "pin"; epId: string; pin: number } | { kind: "free" }
  | { kind: "lug"; material: TopologyMaterial; crimp: LugCrimp; strip: string; lPlus?: string; lMinus?: string };
export type PhysicalEnd = { end: WireEnd; at: EndAttachment };
export type TubePlacement = {
  id: string; material: TopologyMaterial; lengthMm: number; count: number;
  target: { kind: "branch" | "cup"; end: WireEnd } | { kind: "splice"; spliceId: string };
  /** preload: slide on before closing the access end, then position and shrink after joining.
   * afterJoin: install and shrink on the completed joint. A splice preload requires preloadEnd. */
  phase: "preload" | "afterJoin"; preloadEnd?: WireEnd;
};
export type PhysicalTopology = { version: 1; ends?: PhysicalEnd[]; tubes?: TubePlacement[] };
export type PhysicalConnectionEnd = { end: WireEnd } & (
  { kind: "pin"; epId: string; pin: number; conn: string; label: string }
  | { kind: "splice"; spliceId: string; label: string }
  | { kind: "free" }
  | { kind: "lug"; material: { art: string; name: string }; crimp: LugCrimp }
);
export type PhysicalConnection = { idx: number; unit: number; wire: string; from: PhysicalConnectionEnd; to: PhysicalConnectionEnd; shield?: true };
export const wireEndKey = (e: WireEnd) => `${e.idx}.${e.unit}.${e.side}`;
export const sameWireEnd = (a: WireEnd, b: WireEnd) => wireEndKey(a) === wireEndKey(b);
/** Сросток (обжимная гильза, владелец 13.10): концы проводов, соединённые в одной точке, — провод 0,5 с разъёма и три
 *  провода 0,2 к разъёмам и в хвост. Концы в сростке не идут на контакты разъёмов своей стороны. */
export type Splice = { id: string; ends: WireEnd[];
  /** Название сростка по чертежу («Spl1», владелец 26.10, 708К.5); нет поля или пусто — «С1», «С2» по порядку. */
  name?: string };
/** Название сростка везде, где он показан: своё из чертежа, иначе «С» и номер по порядку. */
export const spliceName = (S: Pick<GenState, "splices">, sp: Splice) => (sp.name ?? "").trim() || `С${(S.splices || []).indexOf(sp) + 1}`;
/** Конец в сростке или свободный конец («хвост» без разъёма) — на этой стороне провод не ждёт контакта. */
export function endJoined(S: Pick<GenState, "splices" | "tails">, idx: number, unit: number, side: Side): "splice" | "tail" | null {
  const hit = (e: WireEnd) => e.idx === idx && e.unit === unit && e.side === side;
  if ((S.splices || []).some((s) => s.ends.some(hit))) return "splice";
  return (S.tails || []).some(hit) ? "tail" : null;
}

/** Чего в разводке не хватает (обход 26.12, PRJ-03), данными — слова строк «Проверки» пишет tcGenCheck.ts. */
export type WiringGaps = {
  /** Провода без контакта на всех разъёмах: строка «Кабели», номера, как на схеме («1.2»), и марка. */
  loose: Array<{ idx: number; nums: string[]; name: string }>;
  /** Концы с обжимом по `per` проводов в терминал, где в терминале один провод: контакты; пусто — номеров контактов нет, `wires` проводов на `per` не делятся. `paired` — в скольких
   *  контактах того же разъёма проводов два и больше: двойным нужен не весь разъём. */
  singles: Array<{ epId: string; end: string; conn: string; per: number; wires: number; contacts: number[]; paired?: number }>;
};

export type GenState = {
  /** Версия правил генератора, по которым собрана форма (GEN_RULES_). Нет поля — правила до 17.12: снимок выданной карты,
   *  открытый и не тронутый, собирается байт в байт как раньше («Пересобрать» без правок ревизию не выпускает, #1364).
   *  Новая форма и первая настоящая правка технолога ставят текущую версию. */
  genRules?: number;
  /** Собранная карта писала концы «А/Б» (`build_config.endLetters`, правила 7): буквы остаются и тогда, когда метка правил в сборке
   *  опущена до 3 (нет операции INS_TUT_long) — пересборка такой карты не возвращает «В». Нет поля — буквы по `genRules`. */
  endLetters?: typeof END_LETTERS_AB_;
  /** «Взять марку из БД» (14.12.2026): артикул строки состава (`compMarkKey`; id строки позиционный — `kit-N` — и сдвигается
   *  вместе с составом) → марка БД.ПРОВ, которую технолог принял вместо написанного в
   *  составе наименования («ПВВС 4x0,35» → «ПВВС 4×0,35 PVC»). Состав в расчёте не меняется — меняется то, что уйдёт в карту. */
  compMarks?: Record<string, string>;
  /** Opt-in compiler contract, v1. Omitted on legacy drafts/configs. */
  topology?: PhysicalTopology;
  rework?: ReworkState;
  /** «Контроль ОТК» КБ; нет ключа — каждое изделие. */
  otkMode?: OtkMode;
  otkEvery?: string;
  tab: Tab;
  wires: WireEntry[];
  nextWireIdx: number;
  /** Ответвления проводов (pinoutCheck.addBranch); нет ключа — ответвлений нет. */
  branches?: Branch[];
  /** Сростки и свободные концы, нарисованные вручную (tcGenSplices.ts); нет ключа — их нет. */
  splices?: Splice[];
  tails?: WireEnd[];
  /** «Примечание технолога» (владелец 25.10): отступления от чертежа и чего нет в составе; в черновике и в снимке формы собранной карты. */
  note?: string;
  /** Свои цвета жил, придуманные технологом («болотный» → #6b7a3a): название → hex для схемы, чертежа и ЭТК; нет ключа — их нет. */
  colorHex?: Record<string, string>;
  endpoints: Endpoint[];
  nextEndpointId: number;
  advancedLength: boolean;
  measureMode: "inner" | "outer" | "cut";
  drawingLength: number;
  sharedLengthText: string;
  lenFromCalc: boolean;
  /** Длина коакс-кабеля взята не из наименования: из резки расчёта (`calc`) или из метража кабеля в составе (`bom`). */
  coaxLenFrom?: "calc" | "bom";
  rotor: boolean;
  crimpCut: boolean;
  crimpCutManual: boolean;
  crimpCutSide: string;
  twist: {
    enabled: boolean; mode: "pairs" | "all"; pairs: TwistRow[];
    wires: number[] | null; pitch: string; z0: string; dia: string; diaManual: boolean;
  };
  /** `method` — способ сростка (владелец 16.10: «основа это обжим»): нет поля — пайка (формы и карты до 16.10, SDR_W_W).
   *  `sleeves` — гильза из состава по сросткам: ключ — id сростка схемы (S.splices) или SPLICE_REST_ («все»/«остальные»).
   *  `band` — материал ленточного обжима из того же списка, необязателен. */
  spl: { enabled: boolean; count: string; wires: string; tut: string; tutMat: string; strip: string; fold: boolean;
    method?: SpliceMethod; sleeves?: Record<string, string>; band?: string };
  hs: { enabled: boolean; manual: boolean; rows: HsRow[] };
  mark: boolean;
  /** «Маркировка проводов: откуда → куда» «Сложной сборки» (владелец 26.10, tcGenWireMarks); нет поля — выключена. */
  wireMarks?: WireMarkCfg;
  /** Метки по КД (tcGenMarks); пусто — в маркировку идут бирки из состава, как раньше. */
  markRows: MarkRow[];
  /** «Чем печатаем» метки-трубки состава (10.12, tcGenMarks MARK_PRINTERS); нет поля — по операции расчёта, иначе маркиратор
   *  с резкой, как до 10.12. Сохранённая сборка без поля — по карте своей печати (markPrinterFromConfig). */
  markPrint?: MarkPrinter;
  freeStrip: { enabled: boolean; len: string };
  cap: { enabled: boolean; tut: string; len: string };
  /** «Свободные концы» → «Зачистка и лужение хвостов» (владелец 16.10, 2–3 мм): концы S.tails зачищаются и лудятся — и при
   *  разъёмах стороны В. Нет поля (формы до 16.10) — выключено. Включено — заделка трубкой (cap) не делается. */
  tailTin?: { enabled: boolean; strip: string };
  /** «Свободные концы» → «Наконечник» (владелец 29.10: «нет возможности сделать на свободные концы НШВИ, НКИ и т.д.»): концы
   *  S.tails обжимаются наконечниками. `type` — тип по справочнику наконечников («НШВИ»; пусто — по составу), `arts` — артикул
   *  наконечника на провод (ключ — idx строки «Кабели»; нет — подбор по сечению). Нет поля (формы до 29.10) — выключено.
   *  Длина зачистки — из записи наконечника, нет — «Зачистка хвоста» (tailTin.strip); припуски L+/L− — как у контактов. */
  tailLug?: { enabled: boolean; type: string; arts?: Record<string, string> };
  wrap: { enabled: boolean; slots: WrapSlot[] };
  /** «Нитяной бандаж» «Сложной сборки» (G1, 17.12; tcGenTrunk): нет поля — бандажа нет. Только по правилам генератора 17.12. */
  lace?: LaceState;
  /** Сторона ветвей «Сложной сборки», выбранная технологом (G2, 17.12). Нет поля — сам: у стороны с одним разъёмом
   *  ветвей нет — они на другой, если там разъёмов два и больше; иначе сторона А. Только по правилам генератора 17.12. */
  branchSide?: Side;
  /** «Заливка компаундом» «Сложной сборки» (G3, tcGenGroups): нет поля — включена, если в составе есть компаунд. Только по
   *  правилам генератора 3. */
  pot?: PotState;
  /** «Термоусадка на место разделки» по сторонам — форма до переноса в строку «Кабели» (WireEntry.jacketShrink): читается
   *  запасным значением для кабеля без своего поля и больше не пишется (setCableJacketShrink). */
  jacketShrink?: Partial<Record<Side, JacketShrink>>;
  seal: { enabled: boolean; mat: string; places: string };
  tin: { enabled: boolean; wires: number[] | null; stripLen: string };
  coax: {
    /** Absent in saved state: legacy recipe and cut length. New pure FAKRA seeds opt in. */
    fakraCutStrip?: boolean;
    /** FAKRA / HFM: a cable has two ends — a kit with more is a harness and stops the card (fakraHarnessProblem_). Seeded in new cards; absent in saved ones: they keep the warning. */
    fakraTwoEnds?: boolean;
    lengthBasis?: "finished" | "cut"; finishedLength?: string; lPlusA?: string; lPlusB?: string;
    finishedLengthFrom?: "name" | "calc" | "bom" | "user";
    markMaterial?: "tape" | "tube"; markProtect?: boolean; marks?: CoaxMark[];
    connColor?: ConnColor;
    /** Кабелей в сборке с четверным разъёмом HFM (4 одинаковых кабеля на оба конца); нет — один. */
    cables?: number;
    len: string; tutEnabled: boolean; tutLen: string; pinA: string; pinB: string; coverA: string; coverB: string;
    stripB: boolean; shield: string;
    /** Тип экрана стороны В (владелец 19.10: у разъёмов А и В он может быть разный); нет / пусто — как у А (`shield`). */
    shieldB?: string;
    sideA: CoaxSide; sideB: CoaxSide;
    /** Разделка (владелец 14.10): «machine» — резка с разделкой на роторном станке одной операцией, «separate» — резка,
     *  затем разделка А и В. Станок: "" — по Ø кабеля (coaxMachineAuto_), иначе выбор технолога. */
    stripMode: CoaxStripMode; machine: "" | CoaxMachineKey;
    /** «Контроль КСВН» (владелец 22.10: «1 из 50, всю партию или вообще не проверять»): каждое изделие, выборочно 1 из
     *  `vswrEvery` или без проверки. Нет поля — карта собрана до настройки: операция есть, ЭТК пишет её как раньше. */
    vswrMode?: CoaxVswrMode; vswrEvery?: string;
    /** Почему КСВН не проверяется — текст к «Не проверять» (`vswrControl.reason`); не норма, в операции не идёт. Нет поля — причина не записана. */
    vswrReason?: string;
    /** «Норма заказчика (КД)» (владелец 23.10: «норма заказчика — на этапе ТК, я задаю»): КСВН ≤ max в полосе from…to
     *  МГц по основанию basis. Пусто — норма по комплектующим, как раньше. Уходит в build_config.coax.vswrCustomer. */
    vswrCust?: CoaxVswrCustForm;
    /** «Заводской номер на изделии» (владелец 27.11): метка `FRX.<проект>.КБ<n>.{№}` в середине, одна на изделие; номер
     *  выдаётся при печати. Носитель — markMaterial: этикетка на ленте или напечатанная маркировочная трубка. */
    serialMark?: boolean;
    /** Изделие в номере (владелец 27.11: «либо КБ, либо по кастомному, как в РТС 34.226»): своё обозначение или PN
     *  заказчика; пусто — «КБ<n>». Счётчик номеров — на (проект, изделие). */
    serialProduct?: string;
    /** Профиль этикетки маркиратора ОБ.102: длина этикетки вдоль кабеля → длина прозрачной ТУТ (этикетка + 10 мм). */
    labelProfile?: CoaxLabelProfile;
    /** Длина напечатанной маркировочной трубки, мм (носитель «трубка»); пусто — COAX_SERIAL_TUBE_MM. */
    markTubeLen?: string;
    /** «Паспорт по ВАЦ на каждое изделие» (владелец 27.11): контроль КСВН — каждое изделие, паспорт по замеру. */
    vswrPassport?: boolean;
    /** «Кабель по изготовителю» (владелец 01.12.2026): карточка кабеля, выбранная технологом; пусто — предвыбор по
     *  составу (`coaxCableCard.coaxCardChoice`). Уходит в build_config.coax.cableCard. */
    cableCard?: string;
  };
  selectedTemplates: Record<string, string>;
  manualTemplates: string[];
  times: Record<string, OpTimes>;
  /** Свой порядок операций (ключи opKey) — «Выше/Ниже» в схеме полуфабрикатов; пусто — порядок генератора. Уходит в
      build_config.opOrder и возвращается из него при открытии карты. */
  opOrder: string[];
};

/** Restore before overlaying a saved coax form on a fresh seed. Missing fields mean the old recipe; no `cables` in a saved form is one cable — never the four a fresh HFM seed assumes. */
export function restoreCoaxState(seed: GenState["coax"], saved: Partial<GenState["coax"]>): GenState["coax"] {
  return { ...seed, ...saved, fakraCutStrip: saved.fakraCutStrip, fakraTwoEnds: saved.fakraTwoEnds, cables: saved.cables ?? (seed.fakraTwoEnds ? undefined : seed.cables), lengthBasis: saved.lengthBasis,
    finishedLength: saved.finishedLength, finishedLengthFrom: saved.finishedLengthFrom, lPlusA: saved.lPlusA, lPlusB: saved.lPlusB,
    markMaterial: saved.markMaterial, markProtect: saved.markProtect, marks: saved.marks, connColor: saved.connColor };
}

/** Only the opt-in fields are replaced. Connector choices, tooling, times, route and VSWR stay with the saved form. */
export function coaxReseedPatch(D: GenData, S: GenState): Partial<GenState["coax"]> {
  const g = makeGen(D, S), defaults = coaxMarkDefaults(D.components);
  const info = (pattern: RegExp) => String(Object.entries(D.assemblyInfo || {}).find(([key]) => pattern.test(key))?.[1] || "");
  const fakra = [S.coax.sideA, S.coax.sideB].some((end) => !!end?.kind);
  // FAKRA / HFM labels are printed on the tape of the marker (owner 16.11): it is no row of the kit, so the kit does not have to name it.
  const markMaterial = fakra ? "tape" as const : defaults.markMaterial;
  const marks = coaxMarksFromName(info(/наименование/i), D.projectNo || info(/проект/i), !!S.coax.sideA?.kind && !!S.coax.sideB?.kind);
  const allowance = (end: CoaxSide) => end ? g.matchCoaxRec_(end.art, "", "")?.lPlus || "" : "0";
  const cable = g.coaxBomCableComp_();
  const nameLength = g.asmLenFromName_(), calcLength = cable ? g.calcCutLengths_([cable])[cable.id] : 0;
  const finished = nameLength || calcLength || (cable ? Math.round(qtyNum(cable) * 1000 / g.coaxCables_()) : 0);
  const tube = markMaterial === "tape" ? defaults.protect : sumCoaxMaterial(D.components, g.bomTut_() ?? undefined);
  // A marking tube's piece length is the technologist's: an existing value stays (fresh seed and later reseed agree);
  // only clear protective TUT over tape labels and an empty field are computed from the BOM metres.
  const keepTube = markMaterial !== "tape" && parseDecimal_(S.coax.tutLen) > 0;
  const tubeLength = keepTube ? parseDecimal_(S.coax.tutLen) : tube ? qtyNum(tube) * 1000 / (marks.length || g.coaxFakraMarks_() / g.coaxCables_()) : 0;
  return { fakraCutStrip: fakra,
    lengthBasis: "finished", finishedLength: String(finished || ""), finishedLengthFrom: nameLength ? "name" : calcLength ? "calc" : "bom",
    lPlusA: allowance(S.coax.sideA), lPlusB: allowance(S.coax.sideB), markMaterial,
    markProtect: defaults.markProtect, marks, tutLen: tubeLength > 0 ? String(Math.round(tubeLength * 1e6) / 1e6) : "",
    connColor: defaults.connColor };
}

/** «Заводской номер на изделии» (владелец 27.11). Включить — метка `FRX.<проект>.<изделие>.{№}` в середину, одна на
 *  изделие, с QR-кодом; прежняя метка с номером из PN её не дублирует. Носитель — этикетка на ленте, если не выбран
 *  другой, с прозрачной ТУТ поверх. Изделие — своё обозначение, иначе PN заказчика из наименования, иначе «КБ<n>».
 *  Выключить — метка номера уходит, остальные метки остаются. Смена обозначения — тот же вызов с on = true. */
export function coaxSerialPatch(D: GenData, coax: GenState["coax"], on: boolean): Partial<GenState["coax"]> {
  const own = (coax.marks ?? []).find((mark) => mark.serial);
  const rest = (coax.marks ?? []).filter((mark) => !mark.serial && !(on && mark.place === "middle" && /\{№(?::\d)?\}/.test(mark.text)));
  if (!on) return { serialMark: false, marks: rest };
  const name = String(Object.entries(D.assemblyInfo || {}).find(([key]) => /наименование/i.test(key))?.[1] || "");
  const serialProduct = coax.serialProduct ?? coaxSerialProductFromName(name);
  const mark: CoaxMark = { text: coaxSerialText(D.projectNo || "", serialItem_(D), serialProduct), place: "middle", minMm: own?.minMm || 100,
    scope: "assembly", serial: true, qr: own ? !!own.qr : true };
  return { serialMark: true, serialProduct, marks: [mark, ...rest], markMaterial: coax.markMaterial ?? "tape",
    markProtect: coax.markProtect ?? true };
}

/** Item index of the card for the factory number: the card's own, else «Индекс» of the sheet. */
function serialItem_(D: GenData): string {
  return D.itemIndex || String(Object.entries(D.assemblyInfo || {}).find(([key]) => /индекс/i.test(key))?.[1] || "");
}

/** The factory-number mark always reads the current designation: «КБ1» renumbered to «КБ2» gives FRX.<проект>.КБ2.{№};
 *  a custom designation (34.226, 120907/AA) stays as typed. FAKRA/HFM has no factory-number switch — its marks as they are. */
function withSerialTemplate_(D: GenData, S: GenState): GenState {
  if (!S.coax.serialMark || !S.coax.marks?.some((mark) => mark.serial)) return S;
  const text = coaxSerialText(D.projectNo || "", serialItem_(D), S.coax.serialProduct);
  if (S.coax.marks.every((mark) => !mark.serial || mark.text === text)) return S;
  return { ...S, coax: { ...S.coax, marks: S.coax.marks.map((mark) => (mark.serial ? { ...mark, text } : mark)) } };
}

/** Метки по КД хранят «Что маркируем» словами («Разъём В1 (XHP-2)»): у разъёма без обозначения это имя конца — оно идёт за
 *  правилами карты («Разъём Б1» по правилам 7, прежние — «В1»), и карта, переведённая на новые правила, не печатает «В1»
 *  рядом с «Б1». Имя, которое носит разъём по чертежу (обозначение «Б1» / «В1» у любого конца), — не запасное: такая метка
 *  указывает на него и не переименовывается; занято новое имя — метка остаётся с прежним (markName_).
 *  Надпись метки (`text`, печатается на трубке) меняется только явным переводом карты (`convert`) и возвратом: имя конца, что
 *  подставила «По разъёмам», идёт следом; другая надпись и позиция состава (`kit` — трубка с готовой надписью) — как есть.
 *  Перевод запоминает строку (`old`), и «Вернуть прежние» возвращает её до буквы — и ту, где «Б1» набрали до перевода руками;
 *  у строки, добавленной уже после него, памяти нет — имя конца в ней возвращается к «В1», как его пишут прежние правила. */
export function withEndNames_(S: GenState, ab = endLettersAB_(S), convert = false): GenState {
  if (!S.markRows?.length) return S;
  const real = new Set(S.endpoints.map((e) => (e.label || "").trim()).filter(Boolean));
  const renames = S.endpoints.filter((e) => e.side === "B").flatMap((e, i) => ((e.label || "").trim() ? [] : [[`${ab ? "В" : "Б"}${i + 1}`, `${ab ? "Б" : "В"}${i + 1}`]]))
    .filter(([from, to]) => !real.has(from) && !real.has(to));
  let changed = false;
  const markRows = S.markRows.map((row) => {
    const hit = renames.find(([from]) => markTargetIs(row.target || "", from));
    const target = hit ? row.target.replace(` ${hit[0]}`, ` ${hit[1]}`) : row.target;
    const { old, ...own } = row;
    if (!hit && !(ab ? convert : old)) return row;
    changed = true;
    // Возврат: к имени конца могли добавить «№ изделия» («Б1{№}») — меняется только имя, номер остаётся.
    const bare = ab ? row.text : row.text.replace(/\{№(?::[1-6])?\}/g, "");
    const text = hit && !row.kit && bare.trim() === hit[0] ? row.text.replace(hit[0], hit[1]) : row.text;
    if (ab && convert) return { ...own, target, text, old: { target: row.target, text: row.text } };
    return ab ? { ...row, target } : { ...own, target, text, ...old };
  });
  return changed ? { ...S, markRows } : S;
}

/** Перевод карты на последние правила («Перевести», настройки чужой карты): метки — withEndNames_. Карта уже с «А/Б» (метка
 *  правил опущена до 3) переводится без смены надписей: «В1» на ней набрали руками. */
export const convertRules_ = (S: GenState): GenState => withEndNames_({ ...S, genRules: GEN_RULES_ }, true, !endLettersAB_(S));

/** «По разъёмам» второй раз: строка разъёма без обозначения, у которого метка с именем конца уже есть («В1» или «Б1» — карта
 *  могла сменить правила, а надпись остаться), не дописывается — иначе на разъём напечатают две трубки. */
export function newMarkRows_(current: MarkRow[], rows: MarkRow[], connectors: Array<{ key?: string; name: string }>): MarkRow[] {
  return rows.filter((row) => {
    const end = connectors.find((c) => markTargetIs(row.target, c.name)), key = end ? end.key ?? end.name : "";
    const names = end ? [key, endNameOf_(key, true)] : [];
    return !names.includes(row.text.trim()) || !current.some((have) => have.target.trim() === row.target.trim() && names.includes(have.text.trim()));
  });
}

/** Имена полей припусков коаксиала (`name` в форме): поле находится по ним, подпись «Запас В/Б» меняется с правилами карты. */
export const COAX_ALLOWANCE_KEY_ = { A: "coax-allowance-a", B: "coax-allowance-b" } as const;
/** Cut length is always derived from the finished length, never from the previous cut. */
export function coaxCutLength(coax: GenState["coax"]): number | null {
  if (coax.lengthBasis !== "finished") return parseDecimal_(coax.len) || null;
  const values = [coax.finishedLength, coax.lPlusA, coax.lPlusB].map(custNumber);
  if (values.some((v) => v === null || !Number.isFinite(v) || v < 0) || !(values[0]! > 0)) return null;
  return values.reduce<number>((sum, v) => sum + v!, 0);
}

/** `endB` — буква стороны В по правилам карты («Б» — правила 7). */
export function coaxLengthProblem(coax: GenState["coax"], endB = "В"): string {
  if (coax.lengthBasis !== "finished") return "";
  if (coaxCutLength(coax) !== null) return coaxLengthConfirmation(coax);
  return `Для длины готового изделия задайте L и припуски L+ сторон А и ${endB} (БД.КОАКС или вручную).`;
}

export function coaxLengthConfirmation(coax: GenState["coax"]): string {
  if (coax.lengthBasis !== "finished" || !["calc", "bom"].includes(coax.finishedLengthFrom || "")) return "";
  return `L взята из ${coax.finishedLengthFrom === "calc" ? "расчёта" : "состава"} — подтвердите длину готового изделия по КД (без запаса на разъёмы)`;
}

/** Printed marking tube of the factory number (the printer's cassette); the same wording as etk_builder.PRINTED_MARK_MATERIAL. */
const MARK_TUBE_PRINTED_ = "Маркировочная трубка, принтер Supvan TP80E (ОБ.057)";
/** Coax marks that no operation prints (708К. КБ11–14, 04.12): the save is blocked with this text. */
export const COAX_MARKS_UNPRINTED_ = "Метки заданы, но не печатаются — выберите «лента» или включите заводской номер";
/** The same for FAKRA/HFM: their path prints only on tape (no factory-number switch there). */
export const COAX_MARKS_UNPRINTED_FAKRA_ = "Метки заданы, но не печатаются — выберите «лента»";
/** Operations the factory number adds to an ordinary coax card (print, clear cover, label or marking tube). */
const SERIAL_OP_KEYS_ = new Set(["coaxPrintLabel", "coaxProtectCut", "coaxProtectIns", "coaxInsLabel", "coaxHeat", "coaxInsMarkTube", "coaxHeatMarkTube"]);

/** «Контроль ОТК» КБ (03.12): каждое изделие / 1 шт. на партию / 1 из N / без проверки. Уходит в build_config.otkControl. */
export type OtkMode = "all" | "batch" | "sample" | "none";
export type OtkControl = { mode: Exclude<OtkMode, "all">; every: number | null };
export const OTK_SAMPLE_EVERY = 50;

/** build_config.otkControl; «каждое изделие» (по умолчанию) — null: ключа нет и ЭТК собирается как раньше. N < 2 — 1 из 50. */
export function otkControl_(S: Pick<GenState, "otkMode" | "otkEvery">): OtkControl | null {
  if (!S.otkMode || S.otkMode === "all") return null;
  if (S.otkMode !== "sample") return { mode: S.otkMode, every: null };
  const every = parseInt(String(S.otkEvery ?? ""), 10);
  return { mode: "sample", every: every >= 2 ? every : OTK_SAMPLE_EVERY };
}

/** «Контроль ОТК» собранной карты возвращается в форму из build_config.otkControl; ключа нет — «каждое изделие». */
export function withOtkFromConfig(S: GenState, config: unknown): GenState {
  const raw = config && typeof config === "object" ? (config as { otkControl?: { mode?: unknown; every?: unknown } }).otkControl : null;
  const mode = raw && ["batch", "sample", "none"].includes(String(raw.mode)) ? raw.mode as OtkMode : "all";
  const every = mode === "sample" && Number(raw?.every) >= 2 ? String(raw?.every) : String(OTK_SAMPLE_EVERY);
  if (mode === "all") { const { otkMode: _mode, otkEvery: _every, ...rest } = S; return rest; }
  return { ...S, otkMode: mode, otkEvery: every };
}

export type CoaxVswrMode = "all" | "sample" | "none";
export type CoaxVswrControl = { mode: CoaxVswrMode; every: number | null; passport?: true; /** Почему не проверяется — только у «none». */ reason?: string };
export const COAX_VSWR_EVERY = 50;

/** «Контроль КСВН» формы для build_config.coax.vswrControl; нет режима (карта до настройки) — null. N < 2 — 1 из 50. */
export function coaxVswrControl_(coax: Pick<GenState["coax"], "vswrMode" | "vswrEvery" | "vswrPassport" | "vswrReason">): CoaxVswrControl | null {
  // Паспорт по ВАЦ — на каждое изделие: выборочный режим и «Не проверять» с ним невозможны.
  if (coax.vswrPassport) return { mode: "all", every: null, passport: true };
  if (!coax.vswrMode) return null;
  if (coax.vswrMode === "none" && coax.vswrReason?.trim()) return { mode: "none", every: null, reason: coax.vswrReason };
  if (coax.vswrMode !== "sample") return { mode: coax.vswrMode, every: null };
  const every = parseInt(String(coax.vswrEvery ?? ""), 10);
  return { mode: "sample", every: every >= 2 ? every : COAX_VSWR_EVERY };
}
/** Другой режим контроля КСВН: «почему не проверяется» — только у «Не проверять», иной режим её снимает. Пустой строкой, а не без поля: без поля причину
 *  вернула бы сборка карты (genBuildState.withVswrReason). */
export const vswrModePatch_ = (coax: GenState["coax"], vswrMode: CoaxVswrMode): Pick<GenState["coax"], "vswrMode" | "vswrReason"> =>
  ({ vswrMode, ...(vswrMode !== "none" && coax.vswrReason ? { vswrReason: "" } : {}) });

/** Поля «Нормы заказчика (КД)» в форме — как их набрал технолог (запятая или точка). */
export type CoaxVswrCustForm = { max: string; from: string; to: string; basis: string; loss?: string };
/** build_config.coax.vswrCustomer: КСВН ≤ vswrMax в полосе fromMhz…toMhz, основание — ТУ / КД / заказ; затухание
 *  ≤ lossMaxDb, дБ (необязательно) — перекрывает норму затухания по комплектующим. */
export type CoaxVswrCustomer = { vswrMax: number; fromMhz: number; toMhz: number; basis: string; lossMaxDb?: number };

const custNumber = (text: string | undefined) => {
  const trimmed = String(text ?? "").trim().replace(",", ".");
  return trimmed === "" ? null : Number(trimmed);
};

/** Что не так в «Норме заказчика»; пусто — поля пусты (норма по комплектующим) или норма читается. Те же правила
 *  проверяет сервер при «Создать» (coax_vswr.customer_norm). */
export function coaxVswrCustProblem(form: CoaxVswrCustForm | undefined): string {
  if (!form) return "";
  const max = custNumber(form.max), from = custNumber(form.from), to = custNumber(form.to);
  const basis = form.basis.trim();
  if (max === null) return from !== null || to !== null || basis ? "Норма заказчика: укажите КСВН или очистите поля" : "";
  if (!Number.isFinite(max)) return "Норма заказчика: КСВН — число";
  if (max < 1) return "Норма заказчика: КСВН не может быть меньше 1";
  if (from === null || to === null) return "Норма заказчика: укажите полосу — от и до, МГц";
  if (!Number.isFinite(from) || !Number.isFinite(to)) return "Норма заказчика: полоса — числа в МГц";
  if (from <= 0 || from >= to) return "Норма заказчика: начало полосы должно быть больше 0 и меньше конца";
  if (!basis) return "Норма заказчика: укажите основание — ТУ, КД или заказ";
  const loss = custNumber(form.loss);
  if (loss !== null && (!Number.isFinite(loss) || loss <= 0)) return "Норма заказчика: затухание — больше 0 дБ";
  return "";
}

/** Норма заказчика для build_config; поля пусты или с ошибкой — null (ошибку показывает форма и не даёт собрать). */
export function coaxVswrCustomer_(form: CoaxVswrCustForm | undefined): CoaxVswrCustomer | null {
  if (!form || custNumber(form.max) === null || coaxVswrCustProblem(form)) return null;
  const loss = custNumber(form.loss);
  return { vswrMax: custNumber(form.max)!, fromMhz: custNumber(form.from)!, toMhz: custNumber(form.to)!, basis: form.basis.trim().replace(/\s+/g, " "),
    ...(loss !== null ? { lossMaxDb: loss } : {}) };
}

/** Норма по комплектующим из документа ЭТК (`coaxVswrNorm`; при норме заказчика — её `components`): КСВН или null. */
export function componentsVswrMax(document: unknown): number | null {
  const norm = document && typeof document === "object" ? (document as { coaxVswrNorm?: unknown }).coaxVswrNorm : null;
  if (!norm || typeof norm !== "object") return null;
  const record = norm as { source?: unknown; components?: unknown; status?: unknown; vswrMax?: unknown };
  const base = (record.source === "customer" && record.components && typeof record.components === "object" ? record.components : record) as { status?: unknown; vswrMax?: unknown };
  return base.status === "ok" && typeof base.vswrMax === "number" ? base.vswrMax : null;
}

/** Норма заказчика строже, чем позволяют разъёмы по паспорту: технолог предупреждён, сборка не блокируется. */
export function coaxVswrCustStricter(customer: CoaxVswrCustomer | null, components: number | null): boolean {
  return !!customer && components !== null && customer.vswrMax < components;
}

/** Режим контроля КСВН собранной карты возвращается в форму из build_config.coax.vswrControl; у коакс-карты без него
 *  (собрана до настройки) режима нет — ЭТК пересобирается как раньше. Карта не коакс — форма как есть. Норма
 *  заказчика — из build_config.coax.vswrCustomer. */
export function withCoaxVswrFromConfig(S: GenState, config: unknown): GenState {
  const coax = config && typeof config === "object" ? (config as { coax?: unknown }).coax : null;
  if (!coax || typeof coax !== "object") return S;
  const raw = (coax as { vswrControl?: { mode?: unknown; every?: unknown; passport?: unknown; reason?: unknown } }).vswrControl;
  const mode = raw && ["all", "sample", "none"].includes(String(raw.mode)) ? raw.mode as CoaxVswrMode : undefined;
  const vswrReason = mode === "none" && typeof raw?.reason === "string" && raw.reason.trim() ? raw.reason : "";
  const every = mode === "sample" && Number(raw?.every) >= 2 ? String(raw?.every) : String(COAX_VSWR_EVERY);
  const cust = (coax as { vswrCustomer?: Partial<Record<keyof CoaxVswrCustomer, unknown>> }).vswrCustomer;
  const text = (value: unknown) => (value === null || value === undefined ? "" : String(value).replace(".", ","));
  const vswrCust = cust && typeof cust === "object"
    ? { max: text(cust.vswrMax), from: text(cust.fromMhz), to: text(cust.toMhz), basis: String(cust.basis ?? ""),
        ...(cust.lossMaxDb !== undefined && cust.lossMaxDb !== null ? { loss: text(cust.lossMaxDb) } : {}) } : S.coax.vswrCust;
  const vswrPassport = raw?.passport === true && mode === "all";
  // «Кабель по изготовителю» собранной карты возвращается в форму.
  const cableCard = typeof (coax as { cableCard?: unknown }).cableCard === "string" ? (coax as { cableCard: string }).cableCard : S.coax.cableCard;
  return { ...S, coax: { ...S.coax, vswrMode: mode, vswrEvery: every, ...(vswrCust ? { vswrCust } : {}), vswrPassport,
    ...(cableCard ? { cableCard } : {}), ...(vswrReason ? { vswrReason } : {}) } };
}

export type OpSpec = {
  /** Physical-topology dependencies refer to opKey, never to a mutable operation position. */
  dependsOn?: string[]; physicalEnds?: WireEnd[]; tubePlacement?: string; spliceIds?: string[];
  endMaterial?: { art: string; name: string };
  type: string; opKey: string; label: string; side?: Side; ord?: number; epId?: string; crimpEpId?: string; crimpEpIdB?: string;
  tmplHint?: string; cat?: string; termArt?: string; firstTerm?: boolean; wireIdxs?: number[];
  /** Карта, которую операция хочет по правилу, когда tmplHint — замена за её отсутствием (CUT_WIRE+2crimp → +1crimp). */
  tmplWant?: string;
  /** Разъёмный кожух этого разъёма (правила 3) и контакты оплёток экранов — строки карт сборки корпуса и пайки. */
  hoodSplit?: boolean; braidContacts?: string; /** Правила 5: провода разъёма — монтажные, без экрана и оболочки: листу кожуха нечего говорить об экране и оболочке. */ hoodPlain?: true;
  /** «Надеть детали корпуса» (G4, правила 3): детали корпуса из состава и конец, на который их надевают до пайки. */
  housingOn?: Array<{ art: string; end: string; side: Side }>;
  /** Скрутка экрана: куда экран — «скрутить и изолировать», «скрутить в вывод, на корпус», «на контакт А1·5 — 1, …». */
  shieldNote?: string;
  /** «Надеть» коакса: стороны с прижимным экраном — на них гайка, шайба и уплотнитель вместо втулки экрана. */
  clampSides?: Side[];
  /** Разделка концов: lenA/lenB — зачистка конца (у кабеля в оболочке — оболочка), coreA/coreB — зачистка жил кабеля в
   *  оболочке под обжим или пайку (ротор снимает оболочку и зачищает жилы одним проходом, владелец 15.10). */
  strip?: { a: boolean; lenA: string; b: boolean; lenB: string; coreA?: string; coreB?: string;
    /** Коаксиал (G4): оплётка от торца стороны, мм (у коаксиала coreA/coreB — диэлектрик). */
    braidA?: string; braidB?: string }; stripCount?: number;
  /** Какой операция была, пока станок получал диапазон базы или длины нескольких наконечников сразу: время, введённое к ней тогда, остаётся её
   *  временем (opFingerprint). В сборку не идёт. */
  was?: { label: string; tutCount?: number };
  /** Наконечники этой зачистки — только когда длин несколько и операция у каждой своя (`stripLugF`, `stripLugF2`): лист называет их местом операции. */
  lugArts?: string[];
  tutArt?: string; tutName?: string; tutCount?: number; tutSegs?: Array<{ len: string; count: number }>;
  /** Exact materials carried through cut → preload → shrink; never a combined temperature. */
  shrinkMaterials?: Array<{ art: string; name: string }>;
  harness?: boolean; units?: number; twistPairs?: number[][]; wrapKind?: "tape" | SleeveKind; under?: boolean; wrapArt?: string; wrapName?: string;
  /** Длина слоя ТУТ на ветви или стволе, мм (правила 4): время «надеть» (INS_TUT_long) и «усадить» (HEAT_*_long, если её строка «Погонная») — от неё. */
  tubeLen?: string;
  wrapLen?: string; wrapFix?: string; marks?: Array<{ art: string; name: string; qty: number } | MarkSpec>;
  sealArt?: string; sealName?: string; sealQty?: string; sealPlaces?: number; tin?: boolean;
  /** Коакс, резка с разделкой на станке: модель станка (COAX_MACHINES) и разделываемые концы. */
  machine?: string; stripSides?: Side[];
  /** Партия резки с обжимом (владелец 16.10): жил провода в этой операции, когда их меньше, чем в строке «Кабели» (провод
   *  ×2, одна жила — к SYM, другая — к SHF); все разъёмы стороны, что обжимает партия; терминалы партии для формы. */
  wireUnits?: Record<number, number>; crimpEpIds?: string[]; crimpEpIdsB?: string[]; crimpTerms?: string;
  /** Метка-трубка из состава: резка, надевание и усадка маркировки; `tutParts` — отрезки по позициям состава. */
  markTube?: boolean;
  /** Маркировка проводов «откуда → куда» (tcGenWireMarks): печать, надевание и усадка; `markTexts` — надписи по порядку печати. */
  wireMarks?: boolean; markTexts?: string[]; markDist?: string;
  /** Печать меток по КД на трубке TP80E (KD_PRINT_KEY, владелец 07.12): `marks` — метки с Ø-расходником и длиной. */
  kdPrint?: boolean;
  /** Чем печатать маркировку проводов (трубка Ø / лента шириной, владелец 20.11); нет — как до 20.11. */
  markMedia?: MarkMedia;
  /** Прозрачная трубка поверх маркировки проводов (cutWireMarkCover / onWireMarkCover / heatWireMarkCover): её Ø до усадки, мм. */
  coverMm?: number;
  /** Резка на ОБ.019 (cutWire / cutWireStrip): лазерная маркировка провода партии (владелец 20.11). */
  laserMark?: LaserMark;
  /** Метки по КД «Сложной сборки» (26.10): `print` — печать в ПФ «Маркировка», `install` — монтаж на месте метки (ЭТК делит ход по фазам). */
  markPhase?: "print" | "install";
  tutParts?: Array<{ art: string; name: string; count: number; len: string }>;
  /** «Сложная сборка» (владелец 16.10): ПФ схемы генератора, в который входит операция (ключ блока `build_config.route`). */
  pf?: string;
  /** Контроль КСВН коакса: сплошной или выборочный 1 из N (нет — карта до настройки). */
  vswrControl?: CoaxVswrControl;
  /** Коакс FAKRA/HFM: детали комплекта, что берёт операция (в комплектующие ЭТК), и «оснастка не определена» — без строк оснастки. */
  coaxMarks?: CoaxMark[]; markMaterial?: "tape" | "tube"; protective?: boolean; connColor?: ConnColor;
  /** ТУТ на концах обычного коакса рядом с напечатанными метками заводского номера: своя трубка, не защитная. */
  endTut?: boolean;
  /** Маркировочная трубка заводского номера, напечатанная на Supvan TP80E: расходник принтера, не ТУТ состава. */
  printedTube?: boolean;
  parts?: Array<{ art: string; name: string; qty: number; unit?: string }>; noTooling?: boolean;
  /** Нитяной бандаж (type «lace», G1): мест, где (словами листа), расстояние от торца, мм, нить — строка состава целиком. */
  /** Рукав на ствол (правила 5): отступы торцов от разъёмов сторон А и В, мм. */ trunkGap?: { A: string; B: string };
  places?: number; laceEnd?: string; distanceMm?: string; /** Правила 5: расстояние от торца в карте не задано — лист говорит «нет в карте». */ laceNoDistance?: true; material?: { art: string; name: string; qty: number; unit: string };
  /** ТУТ поверх бандажа (lace, G1): материал и длина отрезка на место, мм ("" — по чертежу). */
  cover?: { art: string; name: string; lengthMm: string };
  /** Детали корпуса операции (insHousing → контракт сборщика ЭТК, T2): на один корпус, в единице строки состава. */
  housingParts?: Array<{ art: string; name: string; qty: number; unit: string }>;
  /** Норма карты к операции не подходит (рукав на ствол на карте INS_TUT, G1): время не берётся из БД.ОП — «норма не
   *  задана — поставьте», сборщик ЭТК предупреждает «не задана норма времени». */
  noNorm?: boolean;
  /** Резка проводов «Сложной сборки»: жилы партии — [строка «Кабели», жила], по ним стрелки к ПФ, что их берут. */
  cutUnits?: Array<[number, number]>;
  /** Монтаж оплётки ветви: оплётку отрезала «Резка оплётки» — материал у резки, здесь его нет. */
  wrapCut?: boolean;
  /** Гильзы сростков своей группы (ПФ «Пайка С1, С2»): позиция состава и число сростков на неё. */
  sleeveItems?: Array<{ art: string; name: string; count: number }>;
  /** Чья операция ПФ «Сложной сборки» — ветвь («А1 «5»») или группа сростков («С1, С2»): в ключе операции ЭТК. */
  branch?: string;
  /** Опрессовка наконечников хвостов: провода (idx строки «Кабели») и число концов каждого с этим наконечником. */
  lugEnds?: Array<{ idx: number; units: number }>;
  /** Операция «× N» (G3, tcGenGroups): концы группы по порядку (контракт сборщика: `epIds`, `units`, `groupEnds`). */
  epIds?: string[];
  /** Ключ операции первого конца группы: её выбранная карта и время переходят к операции «× N». */
  tmplFrom?: string;
  /** Заливка (G3): залитые концы — таблицей концов в сборку (`groupEnds` операции `pot`). */
  potEnds?: string[];
};

/** Схема полуфабрикатов, которую строит «Сложная сборка» (владелец 16.10): блоки — ПФ (`kit` — ПФ-комплект: партия резки,
 *  резка трубок, оплётки, маркировка — делается раз на изделие для нескольких ПФ), стрелки — что идёт из ПФ в ПФ. */
export type PfBlock = { key: string; name: string; kit?: boolean; final?: boolean };
export type PfEdge = { from: string; to: string; items: string[] };
export type PfGraph = { blocks: PfBlock[]; edges: PfEdge[] };

/** Провода партии резки, что идут в один ПФ, — одной строкой: общее начало марки один раз, потом цвета («НВ4 0,12 белый,
 *  синий — 2 шт»; «НВ4 0,2 красный ×2, черный ×2 — 4 шт»). `list` — [марка, штук на изделие]. */
export function wiresItem_(list: Array<[string, number]>): string {
  const words = list.map(([art]) => art.trim().split(/\s+/));
  let common = 0;
  const most = Math.min(...words.map((w) => w.length)) - 1;
  while (common < most && words.every((w) => w[common] === words[0][common])) common++;
  const counted = list.length > 1 && list.some(([, count]) => count > 1);
  const tails = list.map(([, count], i) => `${words[i].slice(common).join(" ")}${counted ? ` ×${count}` : ""}`);
  const head = words[0].slice(0, common).join(" ");
  return `${head ? `${head} ` : ""}${tails.join(", ")} — ${list.reduce((n, [, count]) => n + count, 0)} шт`;
}

/** Терминал в имени ПФ — серия, как её зовут в цеху: «SYM-001T-P0.6» → «SYM», «T-DS1071-SC600» → «T-DS1071». */
export function termShort_(art: string): string {
  const parts = art.trim().split("-");
  return parts[0].length >= 2 || parts.length < 2 ? parts[0] : `${parts[0]}-${parts[1]}`;
}

// ── Константы TcGenInline ─────────────────────────────────────────────────
export const JACKET_STRIP_MM_ = "20";
/** Длина рукава «Термоусадка поверх разъёма» по умолчанию, мм. */
export const SHRINK_LEN_MM_ = "20";
/** Длина трубки «Термоусадка на место разделки» по умолчанию, мм (владелец 15.10). */
export const JACKET_SHRINK_LEN_MM_ = "25";
/** Паяльные разъёмы с корпусом (кожух, хвостовик, гайка): D-Sub/DH/СНП, круглые, коаксиальные — «Сборка корпуса после
 *  пайки» у них включена по умолчанию. */
const HOUSING_CONN_RE_ = /\bd[-\s]?sub\b|\bdb[-\s]?\d|\bde[-\s]?9\b|\bdh[-\s]?\d|\bdhr\b|снп|gx[\s-]*\d|\blp[\s-]*\d|\bsa\d{3,4}\s*\/|lemo|\bm(?:8|12|16)\b|2рм|онц|снц|(?<![а-яёa-z\d])рс[\s-]*\d|xlr|\bdin\b|кругл|circular|\bbnc\b|\bsma\b|\btnc\b|\bn[-\s]?type\b|\bfme\b|\buhf\b|pl[-\s]?259/i;
export const DIODE_RE_ = /tvs|диод|\d[.,]\d\s*ke\d|\bsmbj\d/i;
/** Тип строки состава — обжимной контакт. */
export const TERMINAL_TYPES_ = ["терминал", "terminal", "контакт"];
/** Строка «Клемма» (расчёт пишет так контакт JST SXH, обход 08.12): обжимной контакт, только если она есть в БД.ТЕР —
 *  WAGO, винтовая клемма, FASTON без записи в опрессовку не идут. «Клеммник» и «клеммная колодка» — разъёмы, не сюда. */
export const isKlemmaRow_ = (c: Comp) => /клемма/i.test(c.type || "");
export const LUG_RE_ = /^\s*(?:нки|нви|нвки|ншви|нши|рпи|тмл)(?![а-яa-z])/i;
/** Наконечник по артикулу/наименованию; название из справочника («наконечник втулочный») — запасной ход. */
/** Оплётка по артикулу/наименованию/названию: «XP-3», «XS-5», «Оплетка XS-3»; в названии — ещё слово «оплётка». */
/** Кабель/провод, записанный в расчёте другим типом (725К. КБ2: «Соед | U/UTP 2x2x0,48»): название из справочника начинается
 *  с «Кабель»/«Провод» или артикул — явная марка кабеля. */
export const isCableByName_ = (c: Comp) => /^\s*(?:кабель|провод)(?![а-яa-z])/i.test(c.title || "")
  || /^\s*(?:[uf]\/?utp|пввс|пвам|мгтф|rg[\s-]?\d)/i.test(c.art || "");
const normalizedComps_ = new WeakMap<Comp[], Comp[]>();
/** Состав с исправленным типом: кабель, записанный как «Соед» и т.п., читается как «Провод» (кэш — те же объекты на каждый вызов). */
const isZeroQty_ = (qty: Comp["qty"]) => String(qty ?? "").trim() !== "" && parseDecimal_(qty) === 0;
function typedComps_(list: Comp[]): Comp[] {
  const cached = normalizedComps_.get(list);
  if (cached) return cached;
  // Строка, обнулённая в СПЯ (владелец 25.10: «расчёт не правим, правим СПЯ в ERP»), в сборку не идёт.
  const out = list.filter((c) => !isZeroQty_(c.qty))
    .map((c) => (isCableByName_(c) && !/провод|кабель|wire|cable/i.test(c.type || "") ? { ...c, type: "Провод" } : c));
  normalizedComps_.set(list, out);
  return out;
}
export const isBraidComp_ = (c: Comp) => [c.art, c.name, c.title].some((t) => /^\s*(?:оплетка\s*)?x[ps][\s-]*\d/i.test(t || ""))
  || /оплётк|оплетк/i.test(`${c.name || ""} ${c.title || ""}`);
export const isLugComp_ = (c: Comp) => LUG_RE_.test(`${c.art || ""} ${c.name || ""}`) || (!!c.title && (LUG_RE_.test(c.title) || /^\s*наконечник/i.test(c.title)));
/** Наконечник, выбранный на конце как «разъём» (под пайку): «ПМ6-6», «НКИ…», «Наконечник…» — пайка наконечника, не разъёма. */
export const isLugConn_ = (c: Comp) => isLugComp_(c) || /^\s*пм\s*\d/i.test(`${c.art || ""} ${c.name || ""}`);
export const FOLD_STRIP_MM_ = "10";
const JACKETED_RE_ = /\b\d+\s*P(?:R|AIR)?\b|\b\d+\s*C\s*[*xх×]|\b[SFU]?\/?[SFU]TP\b|\bUSB\b|витая\s*пара|экранир/i;
/** Многожильный кабель в оболочке по стилю UL AWM (владелец 14.10: «UL2575 26AWG» без записи в БД.ПРОВ генератор резал
 *  как 4 отдельных провода): стили 2000–2999 и 20000–29999 — многопроводные (UL2464, UL2547, UL2575, UL2725, UL20276…);
 *  1000-е, 3000-е и 10000-е (UL1007, UL1061, UL3239, UL10368) — одиночный провод. */
export const UL_MULTICORE_RE_ = /\bUL\s*-?\s*2\d{3}\d?(?!\d)/i;
const DEFAULT_LEN_MM_ = "5";
/** Зачистка жил USB-кабеля под пайку (владелец 26.10): 3–4 мм. */
export const USB_CORE_STRIP_ = "3–4";
/** Разделка оболочки USB-кабеля по разъёму конца (владелец 26.10): вилка USB-A — 15 мм, micro-USB и розетка USB-A — 10 мм.
 *  USB-C и разъём без признака пола — null: остаётся прежний умолчательный размер. */
export function usbJacketMm_(art: string, title?: string): string | null {
  const s = `${art || ""} ${title || ""}`;
  if (/micro[\s-]*usb|usb[\s-]*micro/i.test(s)) return "10";
  if (/usb[\s-]*c\b|type[\s-]*c/i.test(s) || !/usb|ds1107/i.test(s)) return null;
  if (/розетк|female|\busb[\s-]*(?:af|fa)\b|\b(?:af|fa)\b|usb[\s-]*a[\s-]*f\b/i.test(s)) return "10";
  if (/вилк|male|штекер|\busb[\s-]*am\b|ds1107/i.test(s)) return "15";
  return null;
}
const RJ_STRIP_MM_ = "40";
const SEAL_RE_ = /герметик|силагерм|компаунд|sealant/i;
const PROTECT_TUBE_RE_ = /тсп[\s-]*\d|стеклотруб/i;
/** Рукав, что надевают на жгут до монтажа второго конца (слой «Оплётка — до обжима контактов»), по его материалу (протокол
 *  663К.2 от 09.12, владелец 11.12): оплётка — режется горячим ножом, торцы оплавлены; защитная трубка ПВХ (кембрик, ТВ-40,
 *  ТВ-50 по ГОСТ 19034-82; группа `cambric` «Оболочек») и гофра (группа `corrugated`) — режутся в размер, надеваются и
 *  ставятся по КД: ничего не оплавляется и не усаживается. */
export type SleeveKind = "braid" | "tube" | "corrugated";
export const PVC_TUBE_RE_ = /кембрик|(?<![а-яёa-z])тв[\s-]*\d{2}(?!\d)|трубк[аи]\s+пвх|пвх[\s-]*трубк/i;
export const CORRUGATED_RE_ = /гофр/i;
/** Термоусадка словами: «термоусадочная», ТУТ, ТТК — такая трубка ПВХ («ТУТ ПВХ», «Трубка ПВХ термоусадочная 6/3») — ТУТ. */
const SHRINK_WORD_RE_ = /термоусад|(?<![а-яёa-z])(?:тут|ттк)(?![а-яёa-z])/i;
/** Кабель с гофрированной оболочкой («…с гофрированной медной трубой») — не гофра-рукав. */
const CABLE_WORD_RE_ = /^\s*(?:кабель|провод)(?![а-яё])/i;
/** Защитная трубка ПВХ по тексту: кембрик, ТВ-nn, «трубка ПВХ» — кроме термоусадочной. */
const isPvcText_ = (s: string) => PVC_TUBE_RE_.test(s) && !SHRINK_WORD_RE_.test(s);
/** Гофра по тексту — кроме кабеля и провода. */
const isCorrugatedText_ = (s: string, c?: Comp) => CORRUGATED_RE_.test(s)
  && !(c && (/провод|кабель|wire|cable/i.test(c.type || "") || CABLE_WORD_RE_.test(c.title || "") || CABLE_WORD_RE_.test(c.name || "")));
/** Не термоусадка, хоть и «трубка»: стеклотрубка, трубка ПВХ, гофра — в ТУТ на пайку и на жгут не идут. */
const notShrink_ = (s: string) => PROTECT_TUBE_RE_.test(s) || isPvcText_(s) || isCorrugatedText_(s);
const compText_ = (c: Comp) => `${c.type || ""} ${c.name || ""} ${c.art || ""} ${c.title || ""}`;
/** Группа материала БД.МАТ по наименованию или артикулу позиции состава ("" — нет в справочнике). */
const matGroupOf_ = (c: Comp, mats: MarkMat[]) => {
  const keys = [c.name, c.art, c.title].map((t) => (t || "").trim().toLowerCase()).filter(Boolean);
  return mats.find((m) => keys.includes(m.name.trim().toLowerCase()) || (!!m.art && keys.includes(m.art.trim().toLowerCase())))?.group || "";
};
/** Вид рукава по материалу: артикул оплётки (XP-3, «оплётка») — оплётка; группа БД.МАТ, если известна (кембрик — трубка
 *  ПВХ, гофра — гофра, прочие — как до 11.12); иначе по тексту: гофра (не кабель), трубка ПВХ (не термоусадочная); иначе —
 *  оплётка, как до 11.12. */
export function sleeveKindOf_(c: Comp | null | undefined, mats: MarkMat[] = []): SleeveKind {
  if (!c || isBraidComp_(c)) return "braid";
  const text = compText_(c), group = matGroupOf_(c, mats);
  if (group) return /гофр|corrugated/i.test(group) ? "corrugated" : /кембрик|cambric/i.test(group) ? "tube" : "braid";
  if (isCorrugatedText_(text, c)) return "corrugated";
  if (isPvcText_(text)) return "tube";
  return "braid";
}
/** Слова и карты рукава: резка, надевание, именительный («Оплётка XP-3 300 мм») и винительный («Надеть оплётку»). */
export const SLEEVE_KINDS_: Record<SleeveKind, { cut: string; on: string; noun: string; acc: string; gen: string }> = {
  braid: { cut: "CUT_NEYLON", on: "INS_BRAID", noun: "Оплётка", acc: "оплётку", gen: "оплётки" },
  // Трубка ПВХ: резка — как длинной трубки (CUT_TUT_long), надевание — норма «Надеть трубку» (INS_TUT); ход операции пишет
  // сервер (etk_builder PVC_TUBE_*), без шагов термоусадки.
  tube: { cut: "CUT_TUT_long", on: "INS_TUT", noun: "Трубка ПВХ", acc: "трубку ПВХ", gen: "трубки ПВХ" },
  corrugated: { cut: "CUT_гофра", on: "INS_гофра_неразрез", noun: "Гофра", acc: "гофру", gen: "гофры" },
};
/** Материал рукава в подписи после его слова: «Трубка ТВ-50 ПВХ 8мм…» → «ТВ-50 ПВХ 8мм…» (не «трубки ПВХ Трубка …»);
 *  оплётка — как есть. */
/** «трубки ПВХ» / «трубку ПВХ» / «Трубка ПВХ» в подписи — «ПВХ» только когда материал сам его не называет
 *  («Резка трубки ТВ-50 ПВХ 8мм…», не «трубки ПВХ ТВ-50 ПВХ…»; сервер так же правит уже выданные конфиги). */
export const sleeveWord_ = (kind: SleeveKind, form: "cut" | "on" | "noun", arts: string[]) => {
  const words = SLEEVE_KINDS_[kind], word = words[form === "cut" ? "gen" : form === "on" ? "acc" : "noun"];
  return kind === "tube" && arts.length && arts.every((art) => /ПВХ/i.test(art)) ? word.replace(/\s*ПВХ$/, "") : word;
};
export const sleeveArt_ = (kind: SleeveKind, art: string) => (kind === "braid" ? art : art.replace(/^\s*(?:трубк[аи]|труб[аы]|гофр[аы])\s+/i, "") || art);
export const WRAP_SLOTS_ = ["", "2", "3", "4"];
const CRIMP_CUT_MIN_WIRES_ = 300;
// Резка + обжим + лужение одним станком (BZW-5.0+Z) выгоднее трёх операций (CUT_WIRE+1strip 600 с + 5 с/пр.,
// PRS_TERMINAL_auto 1800 + 6, SDR_tin 120 + 5 — против 3600 + 4 по БД.ОП) уже с 90 проводов в партии; 300 у обжима
// при резке — тот же расчёт без лужения (CUT_WIRE_auto 180 + 3,5 и PRS_TERMINAL_auto против CUT_WIRE+1crimp 3600 + 4).
const CRIMP_TIN_CUT_MIN_WIRES_ = 90;
export const CRIMP_TIN_CODE_ = "CUT_WIRE+1crimp+tin";
/** Обжим обеих сторон на автомате резки: значение `crimpCutSide` и карта БД.ОП/шаблона (4,8 с/пр. против 4 у +1crimp). */
export const CRIMP_BOTH_ = "AB";
const CRIMP_BOTH_CODE_ = "CUT_WIRE+2crimp";
/** Скрутка экрана кабеля в оболочке (БД.ОП «Скрутка экрана»). */
const SHIELD_CODE_ = "TWST_SHILED";
/** Способ присоединения оплёток экранов к контактам паяльного разъёма (G4): «twist» — свить в вывод и
 *  паять в чашку, «jumper» — перемычкой; "" — не задано (решает заказчик; ЭТК не выпускается). */
export type ShieldMethod = "" | "twist" | "jumper";
/** Слова способа в ЭТК (`shieldBundle.method` сборщика: шаг листа «Оплётки экранов — на контакты …: <способ>»). */
export const SHIELD_METHOD_TEXT_: Record<ShieldMethod, string> = { twist: "свить в вывод и паять в чашку", jumper: "перемычкой", "": "не задано" };
/** Выбор «Способ» на форме — с картой скрутки, по которой свивают вывод. */
export const SHIELD_METHOD_OPTIONS_: Array<[ShieldMethod, string]> = [["", "не задано"], ["twist", `свить в вывод (${SHIELD_CODE_}) и паять в чашку`], ["jumper", "перемычкой"]];
/** Марка коаксиального кабеля без записи БД.ПРОВ: «РК 50-0,6-23», «RK75-4-11», «RG-58», «коаксиальный». */
export const COAX_MARK_RE_ = /(?:^|[^\p{L}\d])(?:РК|RK)\s*-?\s*\d{2,3}\s*-\s*\d|(?:^|[^\p{L}\d])RG\s*-?\s*\d{1,3}(?!\d)|коакс/iu;
/** Размеры разделки коаксиала для названия операции: «оболочка 20 мм, оплётка 10 мм, диэлектрик 3 мм»; у сторон разные —
 *  «оболочка А 20 мм, В 15 мм, …»; длины нет («—») — «?». */
export function coaxLayersText_(jacket: { a: string; b: string }, braid: { a: string; b: string }, core: { a: string; b: string }, letterB = "В"): string {
  const mm = (v: string) => (!v || v === "—" ? "? мм" : `${v.replace(".", ",")} мм`);
  const part = (title: string, v: { a: string; b: string }) => {
    const both = [v.a, v.b].filter(Boolean);
    if (!both.length) return "";
    return new Set(both).size === 1 ? `${title} ${mm(both[0])}` : `${title} А ${mm(v.a)}, ${letterB} ${mm(v.b)}`;
  };
  return [part("оболочка", jacket), part("оплётка", braid), part("диэлектрик", core)].filter(Boolean).join(", ");
}
/** Разделка конца коаксиала под пайку: оплётка и диэлектрик от торца, мм («—» — не задано). */
type CoaxLayers_ = { braid: string; core: string };
/** Оплёток на контакт при делении поровну: «по 10», «по 9–10». */
export function shieldShare_(braids: number, contacts: number): string {
  if (braids <= 0 || contacts <= 0) return "";
  const lo = Math.floor(braids / contacts), hi = Math.ceil(braids / contacts);
  return lo === hi ? `по ${lo}` : `по ${lo}–${hi}`;
}
/** Резка коаксиального кабеля без разделки (вкладка «Коакс», разделка отдельно): своя карта, не карта провода. */
export const COAX_CUT_CODE_ = "CUT_COAX_auto";
/** Карта «Монтаж корпуса» прижимного экрана (ERP-шаблон в techcard-library-erp.json). */
const CLAMP_HOUSING_CODE_ = "INS_housing_COAX_clamp";
/** Тип пина коакс-разъёма с цанговым центральным контактом: жила зажимается цангой, пайки центрального контакта нет. */
export const COAX_PIN_COLLET = "цанга";
/** Тип пина «обжим» (владелец 19.10): центральный контакт опрессовывается на жилу — своя операция, не пайка. */
export const COAX_PIN_CRIMP = "обжим";
/** Карта опрессовки центрального контакта; пока её нет в БД.ОП — карта опрессовки коакса (втулки), с пометкой. */
const COAX_PIN_CRIMP_CODE_ = "PRS_PIN_coax";
/** Префикс opKey разделки конца FAKRA/HFM: она входит в блок своей стороны, а не в «Нарезанный кабель» (pf_split.py, routeCards.ts). */
export const FAKRA_STRIP_KEY_ = "coaxSideStrip";
const COLLET_RE_ = /цанг/i;


const OP_CATEGORY_MAP: Record<string, string> = {
  cutWire: "Резка",
  prsTermA: "Опрессовка терминалов (А)",
  insTermA: "Монтаж терминалов (А)",
  prsTermB: "Опрессовка терминалов (В)",
  insTermB: "Монтаж терминалов (В)",
  twist: "Свивка",
  tin: "Лужение",
};

const SOLDER_CONN_MAP: Array<[RegExp, string]> = [
  [/^\s*(?:плата|печатная плата|pcb)(?![a-zа-я])/i, "SDR_PCB"],
  [/xt[\s-]*90/i, "SDR_XT90"], [/xt[\s-]*60/i, "SDR_XT60"], [/xt[\s-]*30/i, "SDR_XT30"],
  [/qs[\s-]*8|\bas[\s-]*150|xt[\s-]*150/i, "SDR_QS8"],
  [/\bsa\d{3,4}\s*\//i, "SDR_SA"], [/gx[\s-]*12|lp[\s-]*12/i, "SDR_GX12"], [/gx[\s-]*16|lp[\s-]*16/i, "SDR_GX16"],
  [/lemo/i, "SDR_LEMO"], [/mr[\s-]*10/i, "SDR_MR10"], [/\brca\b/i, "SDR_RCA"],
  // micro-USB паяется той же картой, что USB-A 2.0: операция одна, распиновка — по КД (владелец 26.10).
  [/micro[\s-]*usb|usb[\s-]*micro/i, "SDR_USB_A_2.0"],
  [/usb[\s-]*c.*3[.,]2|type[\s-]*c.*3[.,]2/i, "SDR_USB_C_3.2"], [/usb[\s-]*c|type[\s-]*c/i, "SDR_USB_C_2.0"],
  [/usb[\s-]*a.*3[.,]2/i, "SDR_USB_A_3.2"], [/usb[\s-]*a/i, "SDR_USB_A_2.0"],
  [/aux|jack\s*3[.,]5|3[.,]5\s*mm/i, "SDR_AUX"],
  [/крокодил|crocodile|alligator/i, "SDR_крокодилы"],
  [/\bd[-\s]?sub\b|\bdb[-\s]?\d|db9|db15|db25/i, "SDR_DB"], [/\bdh[-\s]?\d|\bdhr\b/i, "SDR_DH"],
  [/lemo/i, "SDR_LEMO"],
  [/banana|банан/i, "SDR_BANANA"], [/^\s*(?:нк|пм)\s*\d/i, "SDR_НК"],
  [DIODE_RE_, "SDR_W_W"],
  [/7-0026|d\s*2[.,]5\s*[xх]\s*d?\s*0[.,]7/i, "SDR_AUX"],
];

// ── Чистые помощники ──────────────────────────────────────────────────────
/** «1 кабель», «4 кабеля», «5 кабелей». */
export function pluralRu(n: number, one: string, few: string, many: string) {
  const d = n % 10, dd = n % 100;
  return d === 1 && dd !== 11 ? one : d >= 2 && d <= 4 && (dd < 12 || dd > 14) ? few : many;
}

/** Свой порядок операций поверх порядка генератора: операции из `order` встают на места друг друга в его порядке,
    новые (их в `order` нет) остаются там, куда их поставил генератор; операция, отделённая от известной (`tmplFrom`: зачистка под наконечники другой длины), идёт сразу за
    ней. `after` — операция → те, раньше которых её не сделать: стоит она раньше — уходит сразу за последнюю из них. «Первая опрессовка» — у первой по новому порядку. */
export function applyOpOrder(ops: OpSpec[], order: string[], after?: ReadonlyMap<string, readonly string[]>): OpSpec[] {
  if (!order.length) return ops;
  const rank = new Map(order.map((key, index) => [key, index])), here = new Set(ops.map((op) => op.opKey));
  const split = new Set(ops.filter((op) => !rank.has(op.opKey) && !!op.tmplFrom && rank.has(op.tmplFrom) && here.has(op.tmplFrom)));
  const known = ops.filter((op) => rank.has(op.opKey)).sort((a, b) => rank.get(a.opKey)! - rank.get(b.opKey)!);
  let next = 0;
  const placed = ops.filter((op) => !split.has(op)).map((op) => (rank.has(op.opKey) ? known[next++] : op));
  const sorted = inTurn_(placed.flatMap((op) => [op, ...[...split].filter((part) => part.tmplFrom === op.opKey)]), after);
  // Re-seeding legacy HFM adds support crimping. Keep it with its end even when
  // the technologist's saved route builds B before A; do not rewrite that order.
  if (ops.some((op) => op.opKey === "coaxFakraCutStrip")) {
    for (const support of ops.filter((op) => op.type === "coaxSupportCrimp" && !rank.has(op.opKey))) {
      sorted.splice(sorted.indexOf(support), 1);
      const at = sorted.findIndex((op) => op.side === support.side);
      sorted.splice(at < 0 ? sorted.length : at, 0, support);
    }
  }
  const firstPrs = sorted.find((op) => op.firstTerm !== undefined);
  return sorted.map((op) => (op.firstTerm === undefined ? op : { ...op, firstTerm: op === firstPrs }));
}
/** Те же операции, но ни одна — не раньше тех, после которых её делают (`after`). Нарушений нет — порядок прежний. */
function inTurn_(ops: OpSpec[], after?: ReadonlyMap<string, readonly string[]>): OpSpec[] {
  if (!after?.size) return ops;
  const here = new Set(ops.map((op) => op.opKey)), done = new Set<string>(), out: OpSpec[] = [];
  const ready = (op: OpSpec) => (after.get(op.opKey) || []).every((key) => done.has(key) || !here.has(key));
  let waiting: OpSpec[] = [];
  const put = (op: OpSpec) => { out.push(op); done.add(op.opKey); const now = waiting.filter(ready); waiting = waiting.filter((x) => !now.includes(x)); now.forEach(put); };
  ops.forEach((op) => { if (ready(op)) put(op); else waiting.push(op); });
  return out;
}

/** Размеры разделки кабеля в оболочке для названия операции: «оболочка 20 мм, жилы 3,5 мм»; у сторон разные —
 *  «оболочка 20 мм, жилы А 3,5 мм, В 5 мм»; длины нет («—») — «?». */
export function jacketCoreText_(jacket: { a: string; b: string }, core: { a: string; b: string }, letterB = "В"): string {
  const mm = (v: string) => (!v || v === "—" ? "? мм" : `${v.replace(".", ",")} мм`);
  const part = (title: string, v: { a: string; b: string }) => {
    const both = [v.a, v.b].filter(Boolean);
    if (!both.length) return "";
    return new Set(both).size === 1 ? `${title} ${mm(both[0])}` : `${title} А ${mm(v.a)}, ${letterB} ${mm(v.b)}`;
  };
  return [part("оболочка", jacket), part("жилы", core)].filter(Boolean).join(", ");
}

/** Свой порядок операций сохранённой карты (`build_config.opOrder`); нет — порядок генератора. */
export function opOrderFromConfig(config: unknown): string[] {
  const raw = config && typeof config === "object" ? (config as { opOrder?: unknown }).opOrder : null;
  return Array.isArray(raw) ? raw.filter((key): key is string => typeof key === "string" && key !== "") : [];
}

/** Подсказка при неверном числе в поле генератора. */
export const NUMBER_INPUT_HINT_ = "введите число, например 150,5";
/** build_config: позиции состава, которых нет ни в одной операции, — технолог собрал ЭТК без них («Создать без них» или
 *  пакетная генерация); ревизия хранит список. */
export const KIT_NOT_IN_OPERATIONS_KEY_ = "kitNotInOperations";
/** «Создать» без длины резки (обход 08.12: сообщение называло несуществующее поле «Длина, мм»). */
export const LENGTH_MISSING_ = "Укажите длину кабелей — поле «Длина по чертежу» в блоке «Кабели».";
/** Число, введённое в поле генератора: «150,5» и «150.5» — 150,5; пробелы и неразрывные пробелы между тысячами
 *  убираются («1 000,5» — 1000,5). Всё остальное — два разделителя, буквы, запятая в конце, минус — ошибка, а не
 *  догадка: 10-кратная длина реза уходит в брак провода (обход 08.12, «150,5» → 1505). Пусто — `value: null` без ошибки. */
export function parseNumberInput_(text: unknown): { value: number | null; error: string } {
  const raw = String(text ?? "").trim();
  if (!raw) return { value: null, error: "" };
  const grouped = /^\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?$/.test(raw);
  const clean = grouped ? raw.replace(/[   ]/g, "") : raw;
  if (!/^\d+(?:[.,]\d+)?$/.test(clean)) return { value: null, error: `«${raw}» — не число: ${NUMBER_INPUT_HINT_}` };
  return { value: Number(clean.replace(",", ".")), error: "" };
}
/** Длина кабеля/провода не больше 50 м (обход 08.12: 100 000 мм проходило как длина реза). */
export const LENGTH_MAX_MM_ = 50000;
/** Правило числового поля: целое, границы; `length` — длина реза (1 мм … 50 м, «1,000» — переспросить); `range` — годится и диапазон «3–4». */
export type NumberRule = { integer?: boolean; min?: number; max?: number; length?: boolean; range?: boolean };
/** Диапазон от меньшего к большему записью засева («3–4»: тире без пробелов), хоть бы его набрали с дефисом или пробелами; не диапазон — "". */
export function numberRange_(text: unknown): string {
  const m = /^(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)$/.exec(String(text ?? "").trim());
  return m && Number(m[1].replace(",", ".")) < Number(m[2].replace(",", ".")) ? `${m[1]}–${m[2]}` : "";
}
/** Полуавтомат зачистки: одна настройка длины (`strip_mm`) на операцию. */
export const STRIP_WIRE_CODE_ = "STRIP_WIRE";
/** Длина зачистки станку — одно число. База пишет её и диапазоном с чертежа («3,0 - 3,5», «5–6», «6,35 - 7,62 (справочно)»): из него — большее
 *  (владелец 07.12: «5–6» под наконечник → 6). Не число и не диапазон — как записано: его не пропустит «Проверить». */
export function cutterStrip_(text: string | null | undefined): string {
  const raw = (text ?? "").trim(), m = STRIP_TEXT_.exec(raw);
  if (!m) return raw;
  return m[2] && Number(m[2].replace(",", ".")) > Number(m[1].replace(",", ".")) ? m[2] : m[1];
}
const STRIP_TEXT_ = /^(\d+(?:[.,]\d+)?)(?:\s*[-–—]\s*(\d+(?:[.,]\d+)?))?(?:\s*мм)?(?:\s*\([^()]*\))?$/i;
/** Одна длина, как бы её ни записали: «3,0 - 3,5 (справочно)» и «3–3.5 мм» — одно; слово — само по себе. */
const stripKey_ = (text: string) => { const m = STRIP_TEXT_.exec(text.trim()); return m ? [...new Set(m.slice(1).filter(Boolean).map((n) => Number(n.replace(",", "."))))].join("–") : text.trim(); };
const ruNum_ = (n: number) => String(n).replace(".", ",");
/** Что не так с числом в поле по его правилу; "" — пусто или верно. «1,000» в длине — переспрос: 1 мм или 1000 мм
 *  (английская запись тысяч стала бы резом 11 мм вместо 1010). */
export function numberInputProblem_(text: unknown, rule: NumberRule = {}): string {
  const raw = String(text ?? "").trim();
  if (rule.range && /[-–—]/.test(raw)) return numberRange_(raw) ? "" : `«${raw}» — ожидается число или диапазон от меньшего к большему, например ${USB_CORE_STRIP_}`;
  const { value, error } = parseNumberInput_(raw);
  if (error) return rule.integer ? `«${raw}» — не число: введите целое число` : error;
  if (value === null) return "";
  if (rule.length && /^\d{1,3}[.,]\d{3}$/.test(raw)) return `Уточните длину: ${ruNum_(value)} мм или ${raw.replace(/[.,]/, "")} мм — введите без разделителя тысяч`;
  if (rule.integer && !Number.isInteger(value)) return `«${raw}» — введите целое число`;
  const min = rule.min ?? (rule.length ? 1 : undefined);
  const max = rule.max ?? (rule.length ? LENGTH_MAX_MM_ : undefined);
  if (min !== undefined && value < min) return `«${raw}» — не меньше ${ruNum_(min)}`;
  if (max !== undefined && value > max) return `«${raw}» — не больше ${ruNum_(max)}`;
  return "";
}
/** Длина реза из поля в форму: число, если оно проходит правило длины; иначе 0 — без длины нет и превью реза, а не рез
 *  1 мм из «1,000» (ошибку поле показывает само, «Создать» стоит). */
export function lengthValue_(text: unknown): number {
  return numberInputProblem_(text, { length: true }) ? 0 : parseNumberInput_(text).value || 0;
}
/** Число поля как строка для сервера: «1 000,5» → «1000.5», «3,5» → «3.5»; запись с точкой («3.50») остаётся как есть;
 *  неверное или пустое — как есть (его останавливает validate). */
export function canonNumber_(text: unknown): string {
  const raw = String(text ?? "");
  const { value } = parseNumberInput_(raw);
  return value === null || !/[,\s]/.test(raw.trim()) ? raw : String(value);
}
export function parseDecimal_(s: unknown): number {
  const strict = parseNumberInput_(s);
  if (strict.value !== null) return strict.value;
  return parseFloat(String(s ?? "").replace(",", "."));
}
const num0 = (s: unknown) => parseDecimal_(s) || 0;
const qtyNum = (c: Comp) => Number(String(c.qty).replace(",", ".")) || 0;
/** Версия правил генератора. 2 — 17.12 (PR 1462 и далее G1, G2): обозначение разъёма вместо «А1» и «X9 «X8»» в названиях,
 *  ТУТ на чашки по Ø провода, состав вне операций целиком, ствол и бандаж, ветви на стороне В, 2РМ и детали корпуса.
 *  3 — 17.12, G3 (tcGenGroups): одинаковые концы одного ПФ — операцией «× N», компаунд — заливкой. Сборка без версии
 *  (`GenState.genRules`) идёт по прежним правилам; по версии 2 — без «× N» и заливки (карты версии 2 уже собирались). */
export const GEN_RULES_ = 7;
/** Правила 7 (22.12): концы провода в подписях операций, категориях, именах ПФ и заголовках формы — «А» / «Б» (было «А» / «В»,
 *  у коаксиала — латинская «(B)»); сборка несёт `endLetters: "АБ"`, по нему лист ЭТК и сервер пишут те же буквы. Ключи концов
 *  «А1» / «В1» (endKey_, связи ЭТК), `side` "A"/"B" и поля lenA/lenB не меняются. Карты версии 6 и ниже собираются, как собирались. */
export const GEN_RULES_LETTERS_ = 7;
/** Значение `build_config.endLetters` карты по правилам 7: концы «А» и «Б». */
export const END_LETTERS_AB_ = "АБ" as const;
/** Правила 6 (21.12, OPS-PICK, ревизия справочника операций 17.12): операция выбирается по справочнику — шаг терминала
 *  числом (две строки монтажа терминалов: до 1,2 мм и от 1,25 мм), слитые строки (MR10 / MR30, GX12 / GX16, оплётка) — по
 *  оставшемуся коду, лента вручную — INS_tape, провода, зачищенные до обжима, — PRS_TERMINAL_press, разъём без своей карты
 *  пайки или корпуса — общей строкой, если она заведена. Карты версии 5 и ниже собираются, как собирались. */
export const GEN_RULES_OPS_ = 6;
/** Правила 5 (18.12, G5): листы пайки «× N» называют другой конец провода, концы названы обозначениями чертежа со стороной, бандаж
 *  называет конец трубки и «расстояние — нет в карте», метки печатаются, а не «надеваются». Карты версии 4 и ниже собираются, как собирались. */
export const GEN_RULES_SHEETS_ = 5;
/** Правила 3 — «× N» и заливка (G3); версия 4 включает и их. */
export const GEN_RULES_GROUPS_ = 3;
/** Правила 4 (17.12): длинная трубка на стволе и ветви (рукав ПВХ, слой ТУТ до усадки) — своя карта INS_TUT_long («Монтаж
 *  длинной трубки», время от длины), слой ТУТ усаживается картой HEAT_*_long, время обеих — от длины слоя (строки «Погонные»). Короткие трубки на контактах, чашках и метки
 *  остаются на INS_TUT. Карты версии 3 и ниже собираются, как собирались (окно «Перевести на новые правила» покажет разницу). */
export const GEN_RULES_TUT_LONG_ = 4;
/** Правила 17.12 (версия 2) — всё, что включено ими, остаётся и в версии 3. */
export const GEN_RULES_1217_ = 2;

// ── Подбор операции по справочнику (правила 6) ──
/** Допуск сравнения шагов, мм: записи «2,54», «2.54», «2.540» — одно число; 2,54 и 2,5 — разные шаги. */
export const PITCH_TOLERANCE_MM_ = 0.005;
/** Шаг терминала из записи БД.ТЕР числом: запятая или точка, лишние нули и «мм» не важны; из «1,25 / 1» и «3,96 (5,08)» —
 *  первое число. Нет числа или не больше нуля («0», «-1,0») — null. */
export function pitchMm_(text: unknown): number | null {
  const m = /-?\d+(?:[.,]\d+)?/.exec(String(text ?? ""));  // «-1,0» — отрицательный, не шаг
  const value = m ? Number(m[0].replace(",", ".")) : NaN;
  return Number.isFinite(value) && value > 0 ? value : null;
}
/** Два шага равны с допуском PITCH_TOLERANCE_MM_. */
export const samePitch_ = (a: number, b: number) => Math.abs(a - b) <= PITCH_TOLERANCE_MM_ + 1e-9;  // 1e-9 — двоичная запись дробей
/** Монтаж терминалов — две строки (ревизия 17.12, № 1): шаг до 1,2 мм — INS_terminal_1.00 (10 с), 1,25 мм и больше и шаг
 *  не известен — INS_terminal_2,54-6,3 (8 с). Коды строк не меняются, меняются их названия. */
export const FINE_PITCH_MAX_MM_ = 1.2;
export const TERMINAL_FINE_CODE_ = "INS_terminal_1.00";
export const TERMINAL_CODE_ = "INS_terminal_2,54-6,3";
export function terminalCodeForPitch_(pitch: number | null): string {
  return pitch !== null && (pitch < FINE_PITCH_MAX_MM_ || samePitch_(pitch, FINE_PITCH_MAX_MM_)) ? TERMINAL_FINE_CODE_ : TERMINAL_CODE_;
}
/** Диапазон шагов из кода строки монтажа терминалов: «INS_terminal_1.25» → [1,25; 1,25], «INS_terminal_2,54-6,3» →
 *  [2,54; 6,3]; не строка монтажа терминалов — null. */
export function terminalCodeRange_(code: string): [number, number] | null {
  const m = /^INS_terminal_(\d+(?:[.,]\d+)?)(?:\s*-\s*(\d+(?:[.,]\d+)?))?$/i.exec(code.trim());
  if (!m) return null;
  const lo = Number(m[1].replace(",", ".")), hi = m[2] ? Number(m[2].replace(",", ".")) : lo;
  return [lo, hi];
}
/** Слитые строки справочника (ревизия 17.12): старый код → код, который остаётся. Правила 6 ставят оставшийся, если его
 *  карта есть в библиотеке; нет — старый (до прохода по данным старые строки действуют, выпуск кода данные не трогает). */
export const MERGED_OPS_: Readonly<Record<string, string>> = {
  "INS_terminal_1.25": TERMINAL_CODE_, "INS_terminal_1.5": TERMINAL_CODE_, "INS_terminal_2": TERMINAL_CODE_,
  SDR_MR30: "SDR_MR10", SDR_GX12: "SDR_GX16", INS_NEYLON: "INS_BRAID",
};
/** Общие строки вместо чужих карт (ревизия 17.12, № 12): пайка и монтаж корпуса разъёма, у которого своей карты нет. Пока
 *  строки не заведены — как раньше (карты нет, «норма — уточнить»). */
export const GENERAL_SOLDER_CODE_ = "SDR_CONN";
export const GENERAL_HOUSING_CODE_ = "INS_housing_CONN";
/** Лента, которую мотают вручную, — INS_tape; самозаворачивающаяся (своя карта INS_WRAP) — по слову в названии. */
export const TAPE_HAND_CODE_ = "INS_tape";
const SELF_WRAP_RE_ = /самозаворач|самосворач|self[\s-]*wrap|split[\s-]*wrap|\bwrap\b/i;
/** Опрессовка провода, зачищенного до обжима (резкой или своей зачисткой), — станок без зачистки. */
export const PRS_PRESS_CODE_ = "PRS_TERMINAL_press";
export const PRS_AUTO_CODE_ = "PRS_TERMINAL_auto";
/** Строка «Проверки» о недоступных правилах (нет INS_TUT_long): окно «Перевести» её не показывает — перевод её не вызывает. */
const UNAVAILABLE_RULES_RE_ = /^В справочнике нет операции \S+ \(карта и строка БД\.ОП\) — правила \d+ недоступны/;
/** Строка окна «Перевести на новые правила»: что (по-русски, с операцией и разъёмом), было, станет; `path` — место в build_config. */
export type RulesChange = { what: string; before: string; after: string; path: string;
  /** Строки одной операции, где артикул и название меняются одинаково, — одной строкой: все места в build_config. */
  paths?: string[] };
/** Строки окна перевода с тем же местом и тем же «было → станет», отличающиеся только «артикул / название», — одной строкой. */
export function mergeRulesRows_(rows: RulesChange[]): RulesChange[] {
  const base = (what: string) => what.replace(/ · (?:артикул|название)$/, "").replace(/, название$/, "");
  const groups = new Map<string, RulesChange[]>();
  rows.forEach((row) => { const key = `${base(row.what)}\u0001${row.before}\u0001${row.after}`; groups.set(key, [...(groups.get(key) || []), row]); });
  return [...groups.values()].map((list) => (list.length === 1 ? list[0]
    : { what: base(list[0].what), before: list[0].before, after: list[0].after, path: list[0].path, paths: list.map((r) => r.path).filter(Boolean) }));
}
/** Названия полей сборки в окне перевода; «{B}» — буква стороны В по правилам карты (configDiff_). */
const RULES_FIELD_RU_: Record<string, string> = { label: "название", branch: "ветвь", tutArt: "трубка", tutName: "трубка, название", tutParts: "отрезки трубок",
  tutSegs: "отрезки трубки", tutCount: "трубок, шт", shrinkMaterials: "материал усадки", name: "название", item: "что передаётся", marks: "метки",
  art: "артикул", len: "длина, мм", count: "шт", cupTube: "ТУТ на чашки",
  // G4: коаксиал — кабель в оболочке с оплёткой; оплётки на контакты.
  strip: "разделка", lenA: "оболочка / зачистка А, мм", lenB: "оболочка / зачистка {B}, мм", coreA: "жилы / диэлектрик А, мм", coreB: "жилы / диэлектрик {B}, мм",
  braidA: "оплётка А, мм", braidB: "оплётка {B}, мм", a: "сторона А", b: "сторона {B}", shieldNote: "экран", shieldBundle: "оплётки на контакты",
  contacts: "контакты", method: "способ", machine: "станок", cardWant: "карта по правилу", wireIdxs: "провода",
  // G3: операция «× N» и заливка компаундом.
  epIds: "концов в операции", lugArts: "наконечники", qty: "количество", unit: "единица", units: "концов, шт", groupEnds: "таблица концов", other: "другой конец", laceNoDistance: "расстояние бандажа", hoodPlain: "кожух: провода без экрана", places: "мест", material: "материал", wires: "провода",
  templateId: "карта", opNum: "карта", tOp: "время на шт., с", tPrep: "подготовка, с", tMachine: "машинное, с", ep: "разъём", firstTerm: "первая опрессовка" };
/** Значение в окне перевода — словами: трубка «ТУТ 2/1мм, черная, 10 мм», а не JSON. */
const rulesText_ = (v: unknown) => {
  const tube = v && typeof v === "object" && !Array.isArray(v) ? v as { art?: unknown; name?: unknown; len?: unknown } : null;
  if (tube && typeof tube.name === "string" && "len" in tube) return [tube.name || String(tube.art || ""), tube.len ? `${String(tube.len)} мм` : ""].filter(Boolean).join(", ").slice(0, 400);
  const row = (x: unknown): string | null => {
    if (!x || typeof x !== "object" || Array.isArray(x)) return typeof x === "string" || typeof x === "number" ? String(x) : null;
    const o = x as Record<string, unknown>;
    // Оплётки на контакты (G4): «1, 20, 21 — свить в вывод и паять в чашку».
    if ("contacts" in o && "method" in o) return `${Array.isArray(o.contacts) ? o.contacts.join(", ") : String(o.contacts || "")} — ${String(o.method || "")}`;
    // Строка таблицы концов «× N»: «X1 — МГТФ 0,2, конт. 1».
    if ("label" in o && "wire" in o && "pin" in o) return `${String(o.label || "")} — ${String(o.wire || "")}, конт. ${String(o.pin || "")}`;
    // Материал (компаунд, нить) и провод: название, количество, единица / длина.
    if ("art" in o || "name" in o) return [String(o.name || o.art || ""), o.qty != null && o.qty !== "" ? `${String(o.qty).replace(".", ",")}${o.unit ? ` ${String(o.unit)}` : " шт"}` : "",
      o.length ? `${String(o.length)} мм` : ""].filter(Boolean).join(", ");
    return null;
  };
  if (Array.isArray(v)) { const parts = v.map(row); if (parts.every((x) => x !== null)) return parts.join("; ").slice(0, 400); }
  else if (v && typeof v === "object") { const one = row(v); if (one !== null) return one.slice(0, 400); }
  return (v == null ? "" : typeof v === "string" ? v : JSON.stringify(v)).slice(0, 400);
};
/** Отличия двух сборок по листьям: списки операций — по `opKey`, блоки ПФ — по `key`, прочие списки — по месту. */
/** `endB` — буква стороны В в названиях полей окна («Б» — карта после перевода на правила 7). */
export function configDiff_(a: unknown, b: unknown, opNames: Map<string, string> = new Map(), endB = "В"): RulesChange[] {
  const fieldRu = (key: string) => (RULES_FIELD_RU_[key] || key).replace("{B}", endB);
  const out: RulesChange[] = [];
  type Ctx = { op?: string; pf?: Map<string, string>; edge?: string };
  const blocks = (cfg: unknown) => new Map(((((cfg as { route?: { blocks?: Array<{ key: string; name?: string }> } })?.route?.blocks) || []).map((x) => [x.key, x.name || x.key])));
  const pfNames = blocks(a);
  const walk = (x: unknown, y: unknown, path: string[], ctx: Ctx) => {
    if (JSON.stringify(x) === JSON.stringify(y)) return;
    const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
    if (isObj(x) && isObj(y)) { for (const k of new Set([...Object.keys(x), ...Object.keys(y)])) walk(x[k], y[k], [...path, k], ctx); return; }
    // Операций стало больше или меньше (G3: концы — одной операцией «× N»): операции — по ключу, ушедшие и новые — строкой
    // с названием, а не весь список одной строкой.
    const keyed = (v: unknown): v is Array<Record<string, unknown>> => Array.isArray(v) && v.every((o) => isObj(o) && "opKey" in o);
    if (path.length === 1 && path[0] === "ops" && keyed(x) && keyed(y)
      && (x.length !== y.length || x.some((o, i) => String(o.opKey) !== String(y[i].opKey)))) {
      const after = new Map(y.map((o) => [String(o.opKey), o])), before = new Set(x.map((o) => String(o.opKey)));
      x.forEach((o) => {
        const key = String(o.opKey), name = String(o.label || opNames.get(key) || key), other = after.get(key);
        if (other) walk(o, other, [...path, `[${key}]`], { ...ctx, op: name });
        else out.push({ what: "Операция уйдёт", before: name, after: "", path: `ops.[${key}]` });
      });
      y.filter((o) => !before.has(String(o.opKey))).forEach((o) => out.push({ what: "Новая операция", before: "", after: String(o.label || o.opKey), path: `ops.[${String(o.opKey)}]` }));
      return;
    }
    // Блоки и стрелки схемы ПФ, которых стало больше или меньше: по ключу блока / паре «откуда → куда», словами (ревью 1495:
    // «Стрелка ПФ undefined: edges [{…}]»).
    const routeList = path.length === 2 && path[0] === "route" && (path[1] === "blocks" || path[1] === "edges");
    if (routeList && Array.isArray(x) && Array.isArray(y) && [...x, ...y].every(isObj)) {
      const edge = path[1] === "edges";
      const pfNamesB = blocks(b);
      const name = (key: unknown) => pfNames.get(String(key)) || pfNamesB.get(String(key)) || "";
      const keyOf = (o: Record<string, unknown>) => (edge ? `${String(o.from)}>${String(o.to)}` : String(o.key));
      const xs = x as Array<Record<string, unknown>>, ys = y as Array<Record<string, unknown>>;
      const ks = (list: Array<Record<string, unknown>>) => list.map(keyOf).join("\u0001");
      if (xs.length !== ys.length || ks(xs) !== ks(ys)) {
        const after = new Map(ys.map((o) => [keyOf(o), o])), had = new Set(xs.map(keyOf));
        const title = (o: Record<string, unknown>) => (edge ? `Стрелка ПФ «${name(o.from)}» → «${name(o.to)}»` : `ПФ «${String(o.name || name(o.key))}»`);
        const items = (o: Record<string, unknown>) => (edge ? (Array.isArray(o.items) ? (o.items as unknown[]).map(String).join("; ") : "") : String(o.name || ""));
        xs.forEach((o) => {
          const other = after.get(keyOf(o));
          if (other) walk(o, other, [...path, `[${keyOf(o)}]`], edge ? { ...ctx, edge: `«${name(o.from)}» → «${name(o.to)}»` } : { ...ctx, op: undefined });
          else out.push({ what: `${title(o)} уйдёт`, before: items(o), after: "", path: `${path.join(".")}.[${keyOf(o)}]` });
        });
        ys.filter((o) => !had.has(keyOf(o))).forEach((o) => out.push({ what: `${title(o)} — новая`, before: "", after: items(o), path: `${path.join(".")}.[${keyOf(o)}]` }));
        return;
      }
    }
    // Номера операций блока ПФ — одной строкой «12, 13, 14 → 14, 15, 16», а не по номеру в списке.
    if (path[0] === "route" && path[path.length - 1] === "ops" && Array.isArray(x) && Array.isArray(y)) {
      out.push({ what: `ПФ «${pfNames.get(path[2]?.slice(1, -1) || "") || ""}»: номера операций`, before: x.map(String).join(", "), after: y.map(String).join(", "), path: path.join(".") });
      return;
    }
    if (Array.isArray(x) && Array.isArray(y) && x.length === y.length) {
      x.forEach((item, i) => {
        const other = y[i] as Record<string, unknown> | undefined;
        const row = item as Record<string, unknown> | undefined;
        if (row && typeof row === "object" && "opKey" in row) walk(item, other, [...path, `[${String(row.opKey)}]`], { ...ctx, op: String(row.label || opNames.get(String(row.opKey)) || row.opKey) });
        else if (row && typeof row === "object" && "key" in row && path[path.length - 1] === "blocks") walk(item, other, [...path, `[${String(row.key)}]`], { ...ctx, op: undefined });
        else if (row && typeof row === "object" && "from" in row && "to" in row && path[path.length - 1] === "edges") walk(item, other, [...path, `[${i}]`], { ...ctx, edge: `«${pfNames.get(String(row.from)) || row.from}» → «${pfNames.get(String(row.to)) || row.to}»` });
        else walk(item, other, [...path, `[${i}]`], ctx);
      });
      return;
    }
    const last = path[path.length - 1] || "";
    const field = fieldRu(last);
    const inner = path.slice(path.findIndex((p) => p.startsWith("[")) + 1).filter((p) => !p.startsWith("[")).map(fieldRu).join(" · ");
    const what = path[0] === "ops" ? (last === "label" ? "Название операции" : `Операция «${ctx.op}»: ${inner || field}`)
      : path[0] === "route" && path[1] === "blocks" ? (last === "name" ? "Название ПФ" : `ПФ «${pfNames.get(path[2]?.slice(1, -1) || "") || ""}»: ${field}`)
        : path[0] === "route" && path[1] === "edges" ? (ctx.edge ? `Стрелка ПФ ${ctx.edge}: ${field}` : `Стрелки ПФ: ${field}`)
          : path[0] === "connections" ? `Таблица соединений: ${path.slice(1).filter((p) => !p.startsWith("[")).join(" · ")}`
            : `Параметры сборки: ${path.join(" · ")}`;
    // Концы «× N» — числом: id концов формы («e12») человеку ничего не говорят, обозначения — в таблице концов.
    const shown = (v: unknown) => (last === "epIds" && Array.isArray(v) ? String(v.length) : rulesText_(v));
    out.push({ what, before: shown(x), after: shown(y), path: path.join(".") });
  };
  walk(a, b, [], {});
  return out;
}
/** Позиционное обозначение разъёма по ЕСКД в подписи формы: «X8», «XS1», «XP12», «Х3» (кириллицей) — оно; название
 *  («GIMBAL», «PWR») и надпись метки («I3», «5») — "" (b2/b3, 17.12). */
export function connDesignation_(label: string | null | undefined): string {
  const text = String(label || "").trim();
  return /^[XХ][A-ZА-ЯЁ]{0,3}\s?\d+(?:[.\-/]\d+)?$/i.test(text) ? text : "";
}
/** Прежнее, нестрогое сравнение артикулов терминала: ни дефисов, ни точек, ни запятых. Значений по нему не берут — «НШВ 2.5-16» и «НШВ 25-16» для него одно, — оно только
 *  подсказывает, на что похож артикул, которого в базе нет (similarTerminals_). */
const looseArt_ = (art: string) => normalizeArt_(oneSpelling(art)).replace(/,/g, "");
export function normalizeArt_(art: string) {
  return String(art || "").toLowerCase().replace(/[\s./()_-]/g, "");
}
/** Строки базы с тем же артикулом, что у найденной (`found` — по тексту `asked`): записан буква в букву, регистр не в счёт, — на катушке или россыпью, смотря что назвал
 *  состав (слово изготовителя впереди не мешает). Так один артикул понимает и сервер (`find_terminal_records`). Архивные — только когда действующих нет. */
function sameArticle_<T extends TerRec>(rows: readonly T[], found: T, asked: string): T[] {
  const plain = (art: string) => art.toLowerCase().trim(), want = terminalKey(asked);
  const own = [found.article, found.articleBag].filter((art): art is string => !!terminalKey(art));
  const name = plain(own.find((art) => terminalKey(art) === want) ?? own.find((art) => want.endsWith(terminalKey(art))) ?? own.find((art) => decimalKey(asked).endsWith(decimalKey(art))) ?? own[0] ?? "");
  const same = rows.filter((row) => [row.article, row.articleBag].some((art) => !!art && plain(art) === name)), live = same.filter((row) => !row.archived);
  return live.length ? live : same;
}
/** D-Sub высокой плотности под пайку (правила 3) — карта SDR_DH, не SDR_DB. Число контактов берётся только там, где оно —
 *  число контактов разъёма: сразу после «D-Sub» / «D-Sub HD», в DA/DB/DC/DD-NN, DH/DHS/DHR-NN, HD/HDB-NN, «NN HD»; серия
 *  CONNFLY DS1035 (трёхрядный HD; DS1036 — IDC, DS1037 — угловой двухрядный — обычные), явное «повышенной плотности».
 *  Обычные DB-9/15/25/37/50 и HD-15 против DB-15 — по числу контактов. */
const HD_COUNT_ = "(?:15|26|44|62|78|104)";
export const DSUB_HD_RE_ = new RegExp([
  "\\bDS1035(?!\\d)", `\\bDH[SR]?[-\\s]?${HD_COUNT_}(?!\\d)`, `\\bHDB?[-\\s]?${HD_COUNT_}(?!\\d)`, `\\b${HD_COUNT_}\\s*HD\\b`,
  `\\bD[A-D][-\\s]?(?:26|44|62|78|104)(?!\\d)`, `D[-\\s]?SUB\\s*HD\\b`, `D[-\\s]?SUB[-\\s]*(?:26|44|62|78|104)(?!\\d)`,
  "повышенной\\s+плотности", "high[-\\s]?density",
].join("|"), "i");
export function isHdDsub_(text: string): boolean {
  return DSUB_HD_RE_.test(text);
}
export function detectSolderConn_(art: string, title?: string): string | null {
  const find = (text: string) => { for (const [re, code] of SOLDER_CONN_MAP) if (re.test(text)) return code; return null; };
  // Артикул (наименование) в приоритете; название из справочника («USB-A вилка под пайку» при артикуле DS1107-W) — запасной ход.
  return find(String(art || "")) || (title ? find(String(title)) : null);
}
export function cableCoresFromName_(value: string) {
  const s = String(value || "");
  const m3 = s.match(/(\d+)\s*[xх×*]\s*(\d+)\s*[xх×*]\s*\d/i);
  if (m3) return Number(m3[1]) * Number(m3[2]);
  const m2 = s.match(/(?:^|[^\d.,])(\d+)\s*[xх×*]\s*(?:\d+(?:[.,]\d+)?(?!\s*[xх×*\d])|AWG)/i);
  if (m2) return Number(m2[1]);
  // «UL2464 24AWG 4C» — 4 проводника (C — conductors) в оболочке.
  const conductors = /(?:^|\s)(\d{1,2})\s*C(?![a-zа-я\d])/i.exec(s);
  return conductors && Number(conductors[1]) >= 2 ? Number(conductors[1]) : 1;
}
export function parseLengthVal_(s: string) {
  if (!s) return 0;
  const m = String(s).replace(",", ".").match(/[\d.]+/);
  return m ? parseFloat(m[0]) : 0;
}
export function twistTakeupFactor_(d: number, p: number) {
  return d > 0 && p > 0 ? Math.sqrt(1 + Math.pow(Math.PI * d / p, 2)) : 1;
}
export function wireQtyFromNorma_(norma: number, baseNorma: number, lengthMm: number) {
  if (norma > 0 && lengthMm > 0) return Math.max(1, Math.floor(norma * 1000 / lengthMm + 1e-9));
  return baseNorma > 0 && norma > 0 ? Math.max(1, Math.round(norma / baseNorma)) : 1;
}
export function twistZ0_(d: number, D: number, p: number, eps: number) {
  if (!(d > 0 && D > d && p > 0 && eps >= 1)) return 0;
  const thetaDeg = Math.atan(Math.PI * D / p) * 180 / Math.PI;
  const q = 0.25 + 0.0004 * thetaDeg * thetaDeg;
  const epsEff = 1 + q * (eps - 1);
  const x = D / d;
  return 120 / Math.sqrt(epsEff) * Math.log(x + Math.sqrt(x * x - 1));
}
export function twistPitchForZ0_(d: number, D: number, z0: number, eps: number) {
  if (!(d > 0 && D > d && z0 > 0 && eps >= 1)) return null;
  let lo = 2, hi = 2000;
  if (z0 <= twistZ0_(d, D, lo, eps)) return { p: lo, reachable: false };
  if (z0 >= twistZ0_(d, D, hi, eps)) return { p: hi, reachable: false };
  for (let i = 0; i < 60; i++) {
    const mid = (lo + hi) / 2;
    if (twistZ0_(d, D, mid, eps) < z0) lo = mid; else hi = mid;
  }
  return { p: Math.round((lo + hi) / 2 * 10) / 10, reachable: true };
}
/** ε_r изоляции по марке (ключ — колонка таблицы Ø без пробелов и дефисов). Серии базы монтажных проводов, которых не
 *  было в СПР.КАБ: МС 16-13 — фторопласт, как МГТФ/МС (2,1); МС 15-11 и МК 26-13 — правило МС (2,1), своего
 *  источника нет; UL3239 — силиконовая резина (UL AWM 3239), как «Силикон» (3,0); ПуГВ — ПВХ, как ПГВА (4,0). Марки вне
 *  базы остаются: Ø у них нет, но ручной Ø со свивкой их ещё встречает. */
const EPS_BY_MARK: Record<string, number> = {
  мгтф: 2.1, мс: 2.1, мс1613: 2.1, мс1511: 2.1, мк2613: 2.1, ptfe: 2.1, m22759: 2.5, txl: 2.3, gxl: 2.3,
  ul1061: 3.5, ul1571: 3.5, ul1007: 3.5, ul1015: 3.5, мгшв: 3.5, нв4: 3.5, flry: 3.5,
  пвам: 4.0, пгва: 4.0, пугв: 4.0, силикон: 3.0, ul3239: 3.0, ркгм: 3.0,
};
/** Провод без Ø в базе монтажных (марка вне 12 серий или размера нет): видимая подсказка вместо молчаливого 0. */
export const WIRE_DIA_MISSING_ = "Ø провода не найден в базе монтажных проводов — задайте вручную";
/** Ø взят из старой таблицы СПР.КАБ (в базе монтажных его ещё нет, wire_dia «По старой таблице»): видно, что не подтверждён. */
export const WIRE_DIA_OLD_ = "Ø провода по старой таблице, не подтверждено источником — проверьте";
const WIRE_DIA_OLD_COLUMN_ = "По старой таблице";
const OLD_FLAG_ = "old:"; // WireDiaRow[OLD_FLAG_ + norm] = 1 — Ø этой марки в строке из старой таблицы
// Латинские буквы, набранные вместо кириллических двойников («MГТФ», «HB-4»), — как cables.hookup_series.
const LATIN_TWINS_: Record<string, string> = { a: "а", b: "в", c: "с", e: "е", h: "н", k: "к", m: "м", o: "о", p: "р", t: "т", x: "х", y: "у" };
/** Марка таблицы Ø в строке артикула: целиком, не частью другой марки (МНВ-4 — не НВ-4, ПуГВнг(А)-LS — не ПуГВ,
 *  МГТФЭ — не МГТФ), пробелы и дефисы внутри названия свободны (cables.hookup_series). Возвращает строку, в которой
 *  марка нашлась (с латиницей, заменённой на кириллицу, если иначе не нашлась), — по ней ищется сечение. */
export function findWireMark_<M extends { norm: string }>(s: string, marks: M[]): { mk: M; s: string } | null {
  const twin = s.replace(/[a-z]/g, (ch) => LATIN_TWINS_[ch] || ch);
  for (const text of twin === s ? [s] : [s, twin]) {
    for (const mk of marks) {
      if (!mk.norm) continue;
      const body = mk.norm.split("").map((ch) => ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[\\s-]*");
      if (new RegExp(`(?:^|[^0-9a-zа-яё])${body}(?![0-9a-zа-яё(])`).test(text)) return { mk, s: text };
    }
  }
  return null;
}
export function isRjConn_(c: Comp) { return /8p8c|rj[\s-]*45/i.test(`${c.art || ""} ${c.name || ""}`); }
/** Начало предупреждения «нет распиновки» — по нему `autoConfig` пакетной генерации не выдаёт карту (tcGenBatch). */
export const NO_PINOUT_ = "Нет распиновки";
function endpointOpKey_(side: Side, ordinal: number, kind: "prs" | "ins" | "solder") {
  const base = side + ordinal;
  if (kind === "solder") return "solderConn" + base;
  if (kind === "ins") return "insTerm" + base;
  return "prsTerm" + base;
}
/** Буква стороны в КЛЮЧЕ конца («А1», «В1» — endKey_, связи ЭТК etk_links, etkEndpoint): не меняется — по ней находятся
 *  сохранённые связи. Подписи по прежним правилам (6 и ниже) пишут ту же букву; по правилам 7 — endLetterRu_. */
export const sideRu_ = (s: string) => (s === "B" ? "В" : "А");
/** Буква конца, которую читает человек (подписи, категории, имена ПФ, заголовки формы): `ab` — «А» / «Б» (правила 7), иначе
 *  прежние «А» / «В». */
export const endLetterRu_ = (s: string, ab: boolean) => (s === "B" ? (ab ? "Б" : "В") : "А");
/** ИМЯ конца для людей из КЛЮЧА («А1», «В1» — хранится в связях, распиновке, ПФ и не меняется): по правилам 7 — «А1» / «Б1»,
 *  по прежним — сам ключ. Обозначение по чертежу (X1, XS2), когда оно есть, подставляет вызывающий. */
export const endNameOf_ = (key: string, ab: boolean) => (ab && key.startsWith("В") ? `Б${key.slice(1)}` : key);
/** Карта пишет концы «А/Б»: выбраны правила 7 и выше (`genRules`, не опущенные rules_) или собранная карта уже писала их. */
export const endLettersAB_ = (S: Pick<GenState, "genRules" | "endLetters">) => (S.genRules || 0) >= GEN_RULES_LETTERS_ || S.endLetters === END_LETTERS_AB_;

/** Контакты провода у разъёма по жилам (владелец 12.10: жилы одного кабеля — на разные разъёмы стороны): k-я позиция —
 *  k-я жила (кабелей × жил), null — эта жила сюда не идёт. Запись — как раньше, «1, 2, 3» или «1-6» с первой жилы
 *  подряд; «11:1-9» — с 11-й жилы на контакты 1…9 (жилы 1–10 сюда не идут); «_» — пропуск одной жилы. Строка старого
 *  сохранения читается как прежде: жилы с первой подряд. Мусор отбрасывается, диапазон не длиннее 200. */
/** Контакты разъёма с двойным обжимом (`doublePins`), где сейчас два провода и больше — по строкам контактов `pins`. */
export function doubledPinsOf_(ep: Pick<Endpoint, "doublePins" | "pins"> | null | undefined): number[] {
  if (!ep?.doublePins?.length) return [];
  const count: Record<number, number> = {};
  Object.values(ep.pins || {}).forEach((text) => parseCorePins_(text).forEach((p) => { if (p != null) count[p] = (count[p] || 0) + 1; }));
  return [...new Set(ep.doublePins)].filter((p) => (count[p] || 0) >= 2).sort((a, b) => a - b);
}

export function parseCorePins_(value: unknown): Array<number | null> {
  const out: Array<number | null> = [];
  String(value ?? "").split(/[,;\s]+/).forEach((token) => {
    if (token === "_") { out.push(null); return; }
    const m = /^(?:(\d+):)?(\d+)(?:-(\d+))?$/.exec(token);
    if (!m) return;
    if (m[1]) {
      const at = Number(m[1]) - 1;
      if (at < 0 || at > 2000) return;
      while (out.length < at) out.push(null);
    }
    const a = Number(m[2]), b = m[3] ? Number(m[3]) : a, step = b >= a ? 1 : -1;
    for (let p = a, n = 0; n < 200; p += step, n++) { if (p > 0) out.push(p); if (p === b) break; }
  });
  while (out.length && out[out.length - 1] == null) out.pop();
  return out;
}

/** Обратно в строку: подряд с первой жилы — «1, 2, 3» (как раньше), после пропуска — «11:1, 2, 3». */
export function formatCorePins_(list: ReadonlyArray<number | null | undefined>): string {
  const parts: string[] = [];
  let gap = false;
  list.forEach((pin, k) => {
    if (pin == null || !(pin > 0)) { gap = true; return; }
    parts.push(gap ? `${k + 1}:${pin}` : String(pin));
    gap = false;
  });
  return parts.join(", ");
}

/** Распиновка провода в порядке записи: «3, 1, 2» → [3, 1, 2], «1-6» → 1…6, «6-1» → 6…1. Повторы остаются (двойной
 *  обжим: «1, 1, 2, 2»), мусор и пропуски жил отбрасываются, диапазон не длиннее 200 (etk_builder._pins — то же, но для
 *  рисунка). Контакты разъёма без привязки к жилам — parseCorePins_ без пропусков. */
export function parsePinList_(value: unknown): number[] {
  return parseCorePins_(value).filter((p): p is number => p != null);
}

/** Запись провода из БД.ПРОВ, нужная генератору: марка, число жил, цвета жил по порядку и экран. */
export type CableRec = { mark: string; cores: number; colors: string[];
  /** «Цвета жил» записи многожильного кабеля по порядку жил («белый, коричневый, белый/синий»); нет поля — не задано. */
  coreColors?: string[]; screen: string; kind?: CableKind_; /** «Цвет» строки (монтажные — строка на цвет). */ color?: string; /** «Артикул поставщика» — запасное имя для поиска. */ supplierCodes?: string[];
  /** «Наружный диаметр, мм» записи (первое число поля); нет — не задан. */ od?: number;
  /** «AWG» и «Сечение, мм2» записи — как записаны: сечение провода, в названии которого его нет (terSection.sectionOf). */ awg?: string; mm2?: string };
/** Список БД.ПРОВ, в котором лежит запись (`cable_kind` API): монтажный, многожильный, LAN, коаксиал. */
export type CableKind_ = "wire" | "multi" | "lan" | "coax";
const CABLE_KINDS_ = ["wire", "multi", "lan", "coax"];
/** Строка БД.ПРОВ (поля по шапке листа) → CableRec; без марки — null. */
export function cableRecFromFields(f: Record<string, string>, kind?: string | null): CableRec | null {
  const field = (name: string) => String(Object.entries(f).find(([key]) => key.trim().toLowerCase() === name.toLowerCase())?.[1] ?? "").trim();
  const mark = field("Марка");
  if (!mark) return null;
  const cores = parseInt(field("Число жил"), 10);
  const colors = field("Цвета").split(/[,;]+/).map((s) => s.trim()).filter(Boolean);
  const coreColors = parseCoreList(field(CORE_COLORS_FIELD));
  const codes = field("Артикул поставщика").split(/[;,]+/).map((x) => x.replace(/^[^:]*:\s*/, "").trim()).filter(Boolean);
  const odText = /\d+(?:[.,]\d+)?/.exec(field("Наружный диаметр, мм"));
  const od = odText ? parseDecimal_(odText[0]) : 0;
  return { mark, cores: cores > 0 ? cores : 0, colors, ...(coreColors.length ? { coreColors } : {}), screen: field("Экран"), ...(field("Цвет") ? { color: field("Цвет") } : {}), ...(codes.length ? { supplierCodes: codes } : {}), ...(kind && CABLE_KINDS_.includes(kind) ? { kind: kind as CableKind_ } : {}), ...(od > 0 ? { od } : {}),
    ...(field("AWG") ? { awg: field("AWG") } : {}), ...(field("Сечение, мм2") ? { mm2: field("Сечение, мм2") } : {}) };
}
/** Экранирован ли кабель по записи БД.ПРОВ: «Экран» заполнен и не «нет»/«—». */
export const cableScreened_ = (rec: CableRec | null) => !!rec && !!rec.screen && !/^(?:нет|без|-|—|–|0)$/i.test(rec.screen.trim());

/** calcCutMm_ (TcGenInline.html:2295): «L=…мм» из требований строки КБn, иначе колонка L (м). */
export function calcCutMm_(o: CalcOp) {
  const m = /L\s*=\s*(\d+(?:[.,]\d+)?)\s*мм/i.exec(o.req || "");
  if (m) return parseDecimal_(m[1]);
  const l = parseDecimal_(o.l);
  return l > 0 ? Math.round(l * 1000) : 0;
}

// ── Начальное состояние (init + populateComponentSelects + сидинги) ─────────
export function emptyState(): GenState {
  return {
    tab: "inter", wires: [], nextWireIdx: 0, endpoints: [], nextEndpointId: 0, advancedLength: false,
    measureMode: "inner", drawingLength: 0, sharedLengthText: "", lenFromCalc: false,
    rotor: true, crimpCut: false, crimpCutManual: false, crimpCutSide: "",
    twist: { enabled: false, mode: "pairs", pairs: [], wires: null, pitch: "", z0: "", dia: "", diaManual: false },
    spl: { enabled: false, count: "1", wires: "3", tut: "", tutMat: "", strip: "", fold: false, method: "sleeve" },
    hs: { enabled: false, manual: false, rows: [] },
    mark: false,
    markRows: [],
    freeStrip: { enabled: false, len: "" },
    cap: { enabled: true, tut: "", len: "" },
    tailTin: { enabled: false, strip: TAIL_STRIP_MM_ },
    wrap: { enabled: false, slots: WRAP_SLOTS_.map(() => ({ mat: "", kind: "tape" as WrapKind, len: "" })) },
    seal: { enabled: false, mat: "", places: "" },
    tin: { enabled: false, wires: null, stripLen: "5" },  // зачистка под лужение по умолчанию 5 мм (владелец 12.10.2026)
    coax: {
      len: "", tutEnabled: true, tutLen: "", pinA: "пайка", pinB: "пайка", coverA: "", coverB: "",
      stripB: false, shield: "обжим", sideA: null, sideB: null, stripMode: "machine", machine: "",
      vswrMode: "all", vswrEvery: String(COAX_VSWR_EVERY),
    },
    selectedTemplates: {}, manualTemplates: [], times: {}, opOrder: [],
  };
}

/** Генератор над данными D и состоянием S. Методы — функции TcGenInline с теми же правилами. */
/** Ключ «Взять марку из БД»: артикул строки состава без регистра и крайних пробелов. */
export const compMarkKey = (art: unknown): string => String(art ?? "").trim().toLowerCase();
/** Название — марка строки БД.ПРОВ (по правилу марки, без учёта «Кабель»/регистра/× и т. п.). */
export const isReferenceMark = (D: GenData, name: unknown): boolean => {
  const key = markKey(name);
  return !!key && (D.cableRecords || []).some((rec) => markKey(rec.mark) === key);
};

/** Что напечатают на проводах — по операциям сборки: трубка и лента маркиратора — `markTexts`, лазер — надписи партий резки, где он
 *  есть (обжим при резке, хвосты и кабели в оболочке он не метит), по одной на печать. */
const wirePrints_ = (ops: OpSpec[]): string[] => ops.flatMap((op) => {
  if (op.wireMarks && op.markTexts) return op.markTexts;
  const laser = op.laserMark;
  if (!laser || (op.type !== "cutWire" && op.type !== "cutWireStrip")) return [];
  return (op.cutUnits || []).flatMap(() => (laser.mode === "full" ? [laser.middle] : [laser.front, laser.back])).filter(Boolean);
});

/** `oldLetters` — сборка без букв правил 7 («В» вместо «Б»): для окна перевода (rulesDiff_), чтобы отделить смену букв от
 *  остальных отличий, и для названия операции в отпечатке введённого времени (форма и пересборка выданных карт). */
export function makeGen(D: GenData, S: GenState, opts: { oldLetters?: boolean } = {}) {
  S = withSerialTemplate_(D, S);
  // Только карты с буквами «А/Б»: у прежних правил «Что маркируем» — как набрано, байт в байт.
  if (endLettersAB_(S)) S = withEndNames_(S, !opts.oldLetters);
  const marks = S.compMarks || {};
  const taken = (c: Comp) => (c.art ? marks[compMarkKey(c.art)] : undefined);
  if (Object.keys(marks).length && D.components?.some(taken)) D = { ...D, components: D.components.map((c) => (taken(c) ? { ...c, name: taken(c)! } : c)) };
  const comps = () => typedComps_(D.components || []);
  const getCompById = (id: string | null | undefined) => (id ? comps().find((c) => c.id === id) || null : null);
  const getByTypes = (types: string[]) => comps().filter((c) => {
    const lc = (c.type || "").toLowerCase();
    return types.some((t) => lc.includes(t));
  });
  const isComplex_ = () => S.tab === "complex";
  const activeWires_ = () => S.wires.filter((w) => w.compId);
  const epById_ = (id: string) => S.endpoints.find((e) => e.id === id) || null;
  // Пустая топология (флаг без концов и трубок — остался от правки и отмены, 389К.3 КБ1: 26 ПФ в одну линию) по правилам
  // 17.12 не включает операционную схему ПФ; по прежним правилам — как было.
  const topologyOn_ = () => isComplex_() && !!S.topology
    && ((S.genRules || 0) < GEN_RULES_1217_ || !!S.topology.ends?.length || !!S.topology.tubes?.length);
  const physicalOverride_ = (end: WireEnd) => topologyOn_() ? S.topology?.ends?.find((x) => sameWireEnd(x.end, end))?.at : undefined;
  function topologyMaterial_(ref: TopologyMaterial): { art: string; name: string } {
    if (!("compId" in ref)) return { art: ref.art, name: ref.name };
    const comp = getCompById(ref.compId);
    return { art: comp?.art || comp?.name || "", name: comp?.name || comp?.art || "" };
  }
  /** Resolves one physical end without walking through a splice. */
  function physicalAt_(end: WireEnd): PhysicalConnectionEnd {
    const own = physicalOverride_(end);
    if (own?.kind === "lug") return { end, kind: "lug", material: topologyMaterial_(own.material), crimp: own.crimp };
    if (own?.kind === "free") return { end, kind: "free" };
    const splice = (S.splices || []).find((s) => s.ends.some((e) => sameWireEnd(e, end)));
    if (splice) return { end, kind: "splice", spliceId: splice.id, label: spliceName(S, splice) };
    if (!own && topologyOn_()) {
      const row = tailLugPlan_().find((r) => r.lug && r.ends.some((e) => sameWireEnd(e, end)));
      if (row?.lug) return { end, kind: "lug", material: { art: lugArt(row.lug), name: lugComp_(row.lug)?.name || `Наконечник ${row.lug.type}` }, crimp: lugCrimpOf(row.lug.type) || "lug" };
    }
    const ep = own?.kind === "pin" ? epById_(own.epId)
      : endJoined(S, end.idx, end.unit, end.side) ? null
        : endpointsOnSide_(end.side).find((e) => parseCorePins_(e.pins?.[end.idx])[end.unit] != null);
    const pin = own?.kind === "pin" ? own.pin : ep ? parseCorePins_(ep.pins?.[end.idx])[end.unit] : null;
    if (ep && pin != null) {
      const comp = getCompById(ep.connId);
      return { end, kind: "pin", epId: ep.id, pin, conn: comp?.art || comp?.name || "", label: ep.label || "" };
    }
    return { end, kind: "free" };
  }
  function physicalPinsAt_(ep: Endpoint, w: WireEntry): Array<{ end: WireEnd; pin: number }> {
    const result: Array<{ end: WireEnd; pin: number }> = [];
    for (let unit = 0; unit < unitCount_(w) + shieldCount_(w); unit++) {
      for (const side of ["A", "B"] as const) {
        const at = physicalAt_({ idx: w.idx, unit, side });
        if (at.kind === "pin" && at.epId === ep.id) result.push({ end: at.end, pin: at.pin });
      }
    }
    return result;
  }
  function physicalConnections_(): PhysicalConnection[] {
    return activeWires_().flatMap((w) => Array.from({ length: unitCount_(w) + shieldCount_(w) }, (_, unit) => {
      const comp = getCompById(w.compId);
      return { idx: w.idx, unit, wire: comp?.art || comp?.name || "",
        from: physicalAt_({ idx: w.idx, unit, side: "A" }), to: physicalAt_({ idx: w.idx, unit, side: "B" }),
        ...(isShieldPos_(w, unit) ? { shield: true as const } : {}) };
    }));
  }
  const endpointsOnSide_ = (side: Side) => S.endpoints.filter((e) => e.side === side);
  const endpointOrdinal_ = (ep: Endpoint) => endpointsOnSide_(ep.side).indexOf(ep) + 1;
  const firstCrimpEndpoint_ = (side: Side) => endpointsOnSide_(side).find((e) => e.method === "crimp") || null;
  const epPer_ = (ep: Endpoint | null) => (isComplex_() ? Math.max(2, parseInt(String(ep?.perTerm ?? ""), 10) || 2) : 2);
  /** Контакты разъёма с двойным обжимом, где сейчас действительно два провода (один терминал на двоих). */
  function epDoublePins_(ep: Endpoint | null): number[] {
    if (!topologyOn_() || !ep?.doublePins?.length) return doubledPinsOf_(ep);
    const pins = Object.fromEntries(activeWires_().map((w) => [w.idx, physicalPinsAt_(ep, w).map((p) => p.pin).join(", ")]));
    return doubledPinsOf_({ doublePins: ep.doublePins, pins });
  }

  /** Разделка оболочки у разъёма: своя у конца (USB — 15/10 мм), иначе «Разделка» кабеля, иначе 20 мм. */
  const epJacketMm_ = (e: Endpoint, w: WireEntry) => (e.jacket || "").trim() || w.jacket || JACKET_STRIP_MM_;
  /** Конец коаксиала под пайку (G4): разделка — оболочка, оплётка, диэлектрик; размеров по умолчанию нет — «—» (не задано). */
  const coaxSolder_ = (e: Endpoint, w: WireEntry) => e.method === "solder" && isCoaxWire_(w);
  const coaxJacketMm_ = (e: Endpoint, w: WireEntry) => (e.jacket || "").trim() || (w.jacket || "").trim() || "—";
  const coaxLayers_ = (e: Endpoint): CoaxLayers_ => ({ braid: (e.shieldStrip || "").trim() || "—", core: solderStripText_(e).trim() || "—" });
  /** Оплётки экранов на контакты паяльного разъёма (G4, правила 3): контакты по порядку без повторов, способ и сколько
   *  оплёток приходит к разъёму (экраны кабелей, чьи жилы идут сюда). null — контакты не заданы. */
  function shieldBundle_(ep: Endpoint): { contacts: number[]; method: ShieldMethod; braids: number } | null {
    if (!groupRules_() || ep.method !== "solder" || topologyOn_()) return null;
    const contacts = [...new Set(parsePinList_(ep.shieldContacts || ""))];
    if (!contacts.length) return null;
    const routed = new Set(routedWireIdxs_(ep));
    const braids = activeWires_().filter((w) => routed.has(w.idx)).reduce((sum, w) => sum + shieldCount_(w), 0);
    return { contacts, method: ep.shieldMethod || "", braids };
  }
  /** Разъёмы с оплётками на контактах без способа (G4): пока способ «не задано», ЭТК не выпускается. */
  const shieldMethodOpen_ = () => S.endpoints.filter((ep) => { const b = shieldBundle_(ep); return !!b && b.braids > 0 && !b.method; });
  /** Длина зачистки обжимного конца (владелец 14.10: «под каждый разъём длину зачистки; если записана — из БД»): введённая у
   *  разъёма (`stripLen`) главнее длины терминала из БД.ТЕР; нет ни той ни другой — «—». Операциям её даёт epStripFor_. `wires` — какие провода конца
   *  зачищают (без них — все). */
  function epStripLen_(e: Endpoint | null | undefined, wires?: readonly WireEntry[]): string {
    return (e && ((e.stripLen || "").trim() || baseStrip_(e, false, wires))) || "—";
  }
  /** Длина из базы под эти провода, как она записана; строки дают разную — null. */
  const baseStrip_ = (e: Endpoint, byMachine: boolean, wires?: readonly WireEntry[]): string | null => oneStrip_(stripRowsAt_(e, wires), byMachine);
  /** Она же — операции, которая этот конец зачищает: станку — одно число (cutterStrip_), человеку — как записано, хоть диапазоном. Строки базы дают этим
   *  проводам разную — «—», как без длины: такую сборку останавливает openStrip_. */
  function epStripFor_(e: Endpoint | null | undefined, byMachine: boolean, wires?: readonly WireEntry[]): string {
    const len = (e && ((e.stripLen || "").trim() || baseStrip_(e, byMachine, wires))) || "—";
    return byMachine ? cutterStrip_(len) : len;
  }
  /** Операцию делает станок с одной настройкой длины: резка или полуавтомат STRIP_WIRE. Решает карта операции — выбранная, иначе та, что просит правило;
   *  остальные зачистки делает человек. */
  const stripsByMachine_ = (spec: Omit<OpSpec, "label">) => /^cutWire/.test(spec.type)
    || (templateCode_(templateIdFor({ ...spec, label: "" })) || spec.tmplHint || "") === STRIP_WIRE_CODE_;
  /** Вкладки, чьи операции идут от концов формы; у остальных («Доработка», КОАКС) резка — не по ним, а концы остались от прежней вкладки. */
  const endsTab_ = () => S.tab === "inter" || S.tab === "complex";
  /** Концы, чья длина идёт в общую разделку сборки (`config.strip`): первый обжимной конец стороны, «Без зачистки (ОТП)», с терминалом. */
  const commonStripEps_ = () => (!endsTab_() ? [] : ["A", "B"] as Side[]).flatMap((side) => {
    const ep = firstCrimpEndpoint_(side);
    return ep?.otp && getCompById(ep.termId) ? [ep] : [];
  });
  /** Длина зачистки, взятая у обжимного конца `ep` для проводов `wires`; `common` — в общую разделку сборки. */
  type StripTake = { ep: Endpoint; wires: readonly WireEntry[]; common?: boolean };
  /** Операция → длины, которые она взяла. Сама операция об этом не говорит: её вид у выданных карт не меняется. */
  const stripEps_ = new Map<string, StripTake[]>();
  let stripTakes_: Array<StripTake & { by: "machine" | "hand" | "shown" }> | null = null;
  /** Кто и для каких проводов берёт длины зачистки обжимных концов. Ответ дают сами операции: что взяла сборка, то на форме видно и проверено, — у конца без терминала тоже. */
  function takes_() {
    if (stripTakes_) return stripTakes_;
    let ops: OpSpec[] = [];
    try { if (endsTab_()) ops = getActiveOps(); } catch { /* схема соединений с ошибками: операций ещё нет, о ней скажет «Проверка» */ }
    stripTakes_ = ops.flatMap((spec) => (stripEps_.get(spec.opKey) || []).map((take) => ({ ...take, by: stripsByMachine_(spec) ? "machine" as const : "hand" as const })));
    // Общую разделку сборки берут лист и очередь любой резки без своей зачистки, чьи бы провода она ни резала; нет таких резок — её печатает только лист сростков.
    if (ops.some((spec) => spec.type === "cutWire" || spec.type === "splice")) for (const ep of commonStripEps_()) {
      const { wires, cut } = commonWires_(ep, ops);
      stripTakes_.push({ ep, wires, common: true, by: cut ? "machine" : "shown" });
    }
    return stripTakes_;
  }
  /** Провода конца, для которых пишется общая разделка: те, что режет резка без своей зачистки; у этого конца таких нет — все. `cut` — такая резка в сборке есть. */
  function commonWires_(ep: Endpoint, ops: readonly OpSpec[]): { wires: WireEntry[]; cut: boolean } {
    const cuts = ops.filter((spec) => spec.type === "cutWire"), here = wiresAt_(ep), own = here.filter((w) => cuts.some((spec) => spec.wireIdxs?.includes(w.idx)));
    return { wires: own.length ? own : here, cut: cuts.length > 0 };
  }
  /** Кто берёт длину зачистки обжимного конца: станок, человек или никто (зачищает пресс). */
  function stripTaker_(ep: Endpoint): "machine" | "hand" | "" {
    const by = takes_().flatMap((take) => (take.ep.id === ep.id ? [take.by] : []));
    return by.some((who) => who !== "hand") ? "machine" : by.length ? "hand" : "";
  }

  const findTerRecord_ = (art: string | undefined): TerRec | null => terLookup_(art).row;
  /** Строка БД.ТЕР по артикулу — как у карты на сервере (`find_terminal_records`): буква в букву, по ключу (terminalKey), без слова изготовителя; нет её — то же с любым знаком дроби
   *  (decimalKey). `several` — под ключом действующие строки разных артикулов: чья нужна, не сказать, и не взята ни одна. */
  function terLookup_(art: string | undefined): { row: TerRec | null; several: string[] } {
    const known = terLookups_.get(art || "");
    if (known) return known;
    let found = terBy_(art, terminalKey);
    if (!found.row && !found.several.length) found = terBy_(art, decimalKey);
    terLookups_.set(art || "", found);
    return found;
  }
  const terLookups_ = new Map<string, { row: TerRec | null; several: string[] }>();
  function terBy_(art: string | undefined, keyOf: (article: string) => string): { row: TerRec | null; several: string[] } {
    let several: string[] = [];
    if (!art) return { row: null, several };
    const records = D.terRecords || [];
    // REEL or BAG article of one row (owner 12.10.2026); the stored spelling is kept, the match ignores it: the key is the server's (terminalKey.ts), and like there a live
    // row goes before an archived one.
    const rowsBy = (same: (article: string) => boolean) => records.filter((r) => [r.article, r.articleBag].some((a) => !!a && same(a)));
    const byKey = (key: string): TerRec | undefined => {
      if (several.length || key.length < TERMINAL_KEY_MIN) return undefined;
      const rows = rowsBy((a) => keyOf(a) === key), live = rows.filter((r) => !r.archived);
      const names = (some: TerRec[]) => [...new Map(some.map((r) => [r.article.toLowerCase().trim(), r.article || r.articleBag || ""])).values()];
      const apart = names(live).length > 1 ? names(live) : !live.length && keyOf === decimalKey && names(rows).length > 1 ? names(rows) : [];
      if (apart.length && !D.terUnmarked) { several = apart; return undefined; }
      return live[0] ?? rows[0];
    };
    const exact = String(art).toLowerCase().trim(), same = rowsBy((a) => a.toLowerCase().trim() === exact);
    let found: TerRec | undefined = same.find((r) => !r.archived) ?? same[0] ?? byKey(keyOf(art));
    if (!found) {
      const words = String(art).trim().split(/\s+/);
      if (words.length > 1) found = byKey(keyOf(words.slice(1).join(" ")));
    }
    if (!found && /\(\s*n\s*\)\s*$/i.test(art)) {
      // JST documents (N) on this contact as a reel quantity change only: https://www.jst.com/resources/faq/
      const base = keyOf(String(art).trim().replace(/^JST\s+/i, "").replace(/\(\s*n\s*\)\s*$/i, ""));
      if (base === keyOf("SYM-001T-P0.6")) found = byKey(base);
    }
    return { row: found || null, several };
  }
  /** Терминалы обжимных концов, от которых сборка ничего не взяла, хотя в БД.ТЕР есть похожее. `like` — похожие по прежнему нестрогому сравнению артикулы (действующие, а нет таких —
   *  архивные): самого артикула в базе нет, его просят исправить. `several` — строки разных артикулов под его ключом: он в базе есть, но чья строка нужна, не сказать. */
  function similarTerminals_(): Array<{ epId: string; key: string; asked: string; like: string[]; several?: string[] }> {
    if (S.tab !== "inter" && S.tab !== "complex") return [];
    const seen = new Set<string>();
    return S.endpoints.flatMap((ep) => {
      const term = ep.method === "crimp" && ep.termId ? getCompById(ep.termId) : null, asked = (term?.art || term?.name || "").trim();
      if (!asked || seen.has(asked)) return [];
      seen.add(asked);
      const { row, several } = terLookup_(asked), like = row || several.length ? [] : similarTo_(asked);
      return several.length || like.length ? [{ epId: ep.id, key: endKey_(ep), asked, like, ...(several.length ? { several } : {}) }] : [];
    });
  }
  function similarTo_(asked: string): string[] {
    const words = asked.split(/\s+/), looks = [asked, ...(words.length > 1 ? [words.slice(1).join(" ")] : [])].map(looseArt_).filter((key) => key.length >= TERMINAL_KEY_MIN);
    for (const key of looks) {
      const hits = (D.terRecords || []).flatMap((r) => { const own = [r.article, r.articleBag].find((a) => !!a && looseArt_(a) === key); return own ? [{ own, archived: !!r.archived }] : []; });
      const live = hits.filter((hit) => !hit.archived), names = new Map((live.length ? live : hits).map((hit) => [terminalKey(hit.own), hit.own]));
      if (names.size) return [...names.values()];
    }
    return [];
  }

  // ── Строки базы для длины зачистки ──
  /** Строки БД.ТЕР с артикулом терминала. Обычно одна — та, что нашлась (findTerRecord_); несколько — на разные сечения, у каждой своя длина зачистки. */
  function terRowsOf_(art: string | undefined): TerRec[] {
    const known = rowsOfArt_.get(art || "");
    if (known) return known;
    const found = findTerRecord_(art), rows = found ? sameArticle_(D.terRecords || [], found, art || "") : [];
    rowsOfArt_.set(art || "", rows);
    return rows;
  }
  const rowsOfArt_ = new Map<string, TerRec[]>();
  const wiresAt_ = (e: Endpoint): WireEntry[] => { const here = new Set(routedWireIdxs_(e)); return activeWires_().filter((w) => here.has(w.idx)); };
  /** Сечение провода, каким его читает сервер, когда берёт нормы листа (terSection.ts): по названию, а нет его там — по строке базы с этой маркой. Похожей марки и
   *  артикула поставщика (cableRecOf_) серверу мало — и здесь тоже. */
  function sectionAt_(w: WireEntry, folded = false): Section {
    const c = getCompById(w.compId);
    rowByMark_ ??= wireRowFinder(D.cableRecords || []);
    return sectionOf(c?.art || c?.name || "", rowByMark_(c?.art || "") ?? rowByMark_(c?.name || ""), D.wireDia?.gostAwg, folded);
  }
  let rowByMark_: ((name: string) => CableRec | null) | null = null;
  /** Строки под провода: каждому — та, из которой сервер берёт нормы листа; сечение её не называет (не известно, не входит ни в одну, входит в несколько) — все,
   *  какими они могли бы быть. */
  const rowsFor_ = <T extends TerRec>(rows: readonly T[], wires: readonly WireEntry[], folded = false): T[] => {
    if (rows.length < 2 || !wires.length) return [...rows];
    const taken = new Set(wires.flatMap((w) => { const own = rowsForSection(rows, sectionAt_(w, folded)); return own.length ? own : rows; }));
    return rows.filter((row) => taken.has(row));
  };
  /** Строки терминала конца, из которых берётся длина под его провода (`wires`; без них — все). */
  const stripRowsAt_ = (e: Endpoint, wires?: readonly WireEntry[]) => rowsFor_(terRowsOf_(getCompById(e.termId)?.art), wires ?? wiresAt_(e), !!e.fold && isComplex_());
  /** Длина, которую строки дают вместе: станку «3,0–3,5» и «3,5» — одно число; дают разную — null. */
  function oneStrip_(rows: readonly TerRec[], byMachine: boolean): string | null {
    const texts = rows.map((row) => (row.strip || "").trim());
    return new Set(texts.map((text) => stripKey_(byMachine ? cutterStrip_(text) : text))).size > 1 ? null : texts[0] ?? "";
  }
  /** Длины зачистки из базы, какие берёт сборка у этого конца: обычно одна, у проводов разного сечения — у каждого своей строки. Повтора нет: сравниваются числа, какими их
   *  показывает поле, — берёт станок (stripTaker_), значит по одному. Длины в базе нет — пусто; какая из строк для провода, по сечению не определить — null. */
  function terStrips_(e: Endpoint): string[] | null {
    const takes = takes_().filter((take) => take.ep.id === e.id && take.by !== "shown"), alone = wiresAt_(e).map((w) => ({ by: "hand", wires: [w] }));
    const all = takes.length ? takes : alone.length ? alone : [{ by: "hand", wires: [] }], machine = stripTaker_(e) === "machine", found = new Map<string, string>();
    for (const { by, wires } of all) {
      const text = baseStrip_(e, by !== "hand", wires);
      if (text === null) return null;
      const key = stripKey_(machine ? cutterStrip_(text) : text);
      if (text && !found.has(key)) found.set(key, text);
    }
    return [...found.values()];
  }

  function routedWireIdxs_(ep: Endpoint) {
    const allIdx = activeWires_().map((w) => w.idx);
    if (topologyOn_()) return activeWires_().filter((w) => physicalPinsAt_(ep, w).length > 0).map((w) => w.idx);
    if (!isComplex_() || !ep.wireIdxs || !ep.wireIdxs.length) return allIdx.slice();
    const set = new Set(ep.wireIdxs);
    return allIdx.filter((i) => set.has(i));
  }
  const endKey_ = (ep: Endpoint) => sideRu_(ep.side) + endpointOrdinal_(ep);
  /** Правила 7: буква конца в подписях — «А» / «Б» (выбранные правила, не опущенные: метка 3 без INS_TUT_long буквы не меняет). */
  const lettersAB_ = () => !opts.oldLetters && endLettersAB_(S);
  const endRu_ = (s: string) => endLetterRu_(s, lettersAB_());
  /** Имя конца для людей без обозначения по чертежу: «А1» / «Б1» по правилам 7 (ключ endKey_ — всегда «А1» / «В1»). */
  const endName_ = (ep: Endpoint) => endRu_(ep.side) + endpointOrdinal_(ep);
  /** «А и В» / «А и Б» — обе стороны словами подписи. */
  const bothRu_ = () => `А и ${endRu_("B")}`;
  /** Правила генератора с 17.12 (версия 2 и выше) или прежние — снимок выданной карты без правок. */
  /** Правила, по которым форма собирается на деле. Правила 6 без операции INS_TUT_long (карта и строка БД.ОП) в справочнике
   *  недоступны: сборка целиком идёт по правилам 3 — с той же меткой 3, что пишет buildConfig (операции и метка не
   *  расходятся; «Проверка» говорит об этом строкой `rulesUnavailableWarnings_`). Правила 4 и 5 — как были (выданные карты
   *  не меняются): операции по своим правилам, метка 3. */
  function rules_(): number {
    const chosen = S.genRules || 0;
    return chosen >= GEN_RULES_OPS_ && !libHasOperation_(TUT_LONG_CODE_) ? GEN_RULES_GROUPS_ : chosen;
  }
  /** Карта и строка БД.ОП с этим кодом есть (как `hasOperation_`; объявлена функцией — правила спрашивают её раньше). */
  function libHasOperation_(code: string): boolean {
    const key = code.toLowerCase();
    return (D.templates || []).some((t) => String(t.title || "").split("|")[0].trim().toLowerCase() === key)
      && (D.ops || []).some((op) => (op.opNumber || "").trim().toLowerCase() === key);
  }
  const newRules_ = () => rules_() >= GEN_RULES_1217_;
  /** Правила G3 (версия 3): одинаковые концы «× N», заливка компаундом. */
  const groupRules_ = () => rules_() >= GEN_RULES_GROUPS_;
  /** Правила 5 (G5): листы называют другой конец провода, сторону и конец трубки. */
  const sheetRules_ = () => rules_() >= GEN_RULES_SHEETS_;
  /** Правила 4: длинная трубка — своей картой, если и карта, и строка БД.ОП с её нормой есть в библиотеке (иначе — INS_TUT). */
  const tutLong_ = () => rules_() >= GEN_RULES_TUT_LONG_ && hasOperation_(TUT_LONG_CODE_);
  /** Карта надевания рукава: трубка ПВХ длиной на ствол или ветвь — INS_TUT_long (правила 4), остальные рукава — как были. */
  const sleeveOnCard_ = (kind: SleeveKind) => (kind === "tube" && tutLong_() ? TUT_LONG_CODE_ : SLEEVE_KINDS_[kind].on);
  /** Карта усадки слоя ТУТ на ветви или стволе: длинная (HEAT_TYT_long / HEAT_TTK_long) по правилам 4, если она есть. */
  const layerHeatCard_ = (glue: boolean) => {
    const long = glue ? "HEAT_TTK_long" : "HEAT_TYT_long";
    return tutLong_() && hasOperation_(long) ? long : glue ? "HEAT_TTK_short" : "HEAT_TYT_short";
  };
  /** Правила 6: подбор операции по справочнику (шаг числом, слитые и общие строки, лента, зачищенные провода). */
  const opsRules_ = () => rules_() >= GEN_RULES_OPS_;
  /** Правила 6: код, оставшийся после слияния строк (MERGED_OPS_), если его карта есть в библиотеке; иначе — тот же код. */
  const survivor_ = (code: string) => {
    const to = opsRules_() ? MERGED_OPS_[code.trim()] : undefined;
    return to && hasTemplateCode_(to) ? to : code;
  };
  /** Конец под ручной обжим, который зачищает резка (правило длины зачистки при резке): «Без зачистки (ОТП)», двойной обжим —
   *  у провода не в оболочке; сложенная жила «Сложной сборки». Обжим при резке — не ручной. */
  const cutStripsEnd_ = (ep: Endpoint) => ep.method === "crimp" && !epCrimpAtCut_(ep) && ((!!ep.fold && isComplex_())
    || ((ep.otp || ep.double || epDoublePins_(ep).length > 0)
      && routedWireIdxs_(ep).some((idx) => { const w = activeWires_().find((x) => x.idx === idx); return !!w && !jacketedAt_(ep, w); })));
  /** Правила 6: строка монтажа терминалов по шагу терминала (числом). Оставшаяся строка (до 1,2 / от 1,25 мм) есть в
   *  библиотеке — она; нет — строка, чей шаг (диапазон кода) совпадает с шагом с допуском, иначе ближайшая; шага нет — "" (как раньше). */
  function terminalCard_(termArt: string): string {
    const rec = termArt ? findTerRecord_(termArt) : null;
    const pitch = pitchMm_(rec?.step);
    const want = terminalCodeForPitch_(pitch);
    if (hasTemplateCode_(want)) return want;
    if (pitch === null) return "";
    const ranged = (D.templates || []).map((t) => String(t.title || "").split("|")[0].trim())
      .map((code) => ({ code, range: terminalCodeRange_(code) })).filter((x): x is { code: string; range: [number, number] } => !!x.range);
    const gap = (r: [number, number]) => (samePitch_(pitch, r[0]) || samePitch_(pitch, r[1]) ? 0 : pitch < r[0] ? r[0] - pitch : pitch > r[1] ? pitch - r[1] : 0);
    const best = ranged.sort((a, b) => gap(a.range) - gap(b.range))[0];
    return best ? best.code : "";
  }
  /** Карта собрана не по последним правилам (окно «Перевести на новые правила»). */
  const rulesBehind_ = () => (S.genRules || 0) < GEN_RULES_;
  /** Обозначение разъёма по чертежу («X8»), если оно задано и у других разъёмов такого нет: два разъёма с одним обозначением
   *  не получают его в названиях (вопрос — designationWarnings_), идут по ключу / номеру по порядку. */
  function designationOf_(ep: Endpoint): string {
    const own = connDesignation_(ep.label);
    if (!own) return "";
    // Правила 5: КД «Xn → Xn» — одно обозначение на двух сторонах изделия не путает: имя разъёма получает сторону (epName_),
    // путает только повтор на одной стороне.
    const same = S.endpoints.filter((e) => connDesignation_(e.label).toLowerCase() === own.toLowerCase() && (!sheetRules_() || e.side === ep.side));
    return same.length > 1 ? "" : own;
  }
  function designationWarnings_(): string[] {
    if (!newRules_() || (S.tab !== "inter" && S.tab !== "complex")) return [];
    const by = new Map<string, Endpoint[]>();
    S.endpoints.forEach((e) => { const d = connDesignation_(e.label); const key = `${d.toLowerCase()}${sheetRules_() ? `|${e.side}` : ""}`; if (d) by.set(key, [...(by.get(key) || []), e]); });
    return [...by.values()].filter((list) => list.length > 1).map((list) =>
      `Обозначение ${connDesignation_(list[0].label)} у ${list.length} разъёмов (${list.map(endName_).join(", ")}) — в названиях операций они идут по ключам; задайте разные.`);
  }
  /** Разъём в названиях операций (b3, 17.12): обозначение по чертежу («X8», «XS1»), если задано, иначе ключ формы «А1».
   *  Подпись-название («GIMBAL», надпись метки «I3») — не обозначение: названия остаются с ключом, как до 17.12. */
  const epName_ = (ep: Endpoint) => {
    const own = newRules_() ? designationOf_(ep) : "";
    if (!own) return endName_(ep);
    // Правила 5: то же обозначение на другой стороне — в названии одиночной операции со стороной («X1 (сторона А)»).
    const onOther = sheetRules_() && S.endpoints.some((e) => e.side !== ep.side && connDesignation_(e.label).toLowerCase() === own.toLowerCase());
    return onOther ? `${own} (сторона ${endRu_(ep.side)})` : own;
  };
  /** Обозначение разъёма в списках «X1…X10» (без стороны: её называет операция). */
  const epBare_ = (ep: Endpoint) => (newRules_() && designationOf_(ep)) || endName_(ep);
  /** Подпись разъёма в таблице соединений: «Сложная сборка» — как задана; «Межплатная» — только обозначение по чертежу
   *  (поле появилось 17.12; подпись, оставшаяся от другой вкладки, соединения не меняет). */
  const connLabel_ = (ep: Endpoint) => (isComplex_() ? (ep.label || "").trim() : newRules_() ? designationOf_(ep) : "");

  /** Соединения жила за жилой: у k-й жилы провода — её контакт на первом разъёме (А раньше В) ↔ её контакт на каждом
   *  следующем разъёме. Жилы одного кабеля расходятся по разъёмам стороны (жилы 1–10 → В1, 11–19 → В2); жила с контактом
   *  на двух разъёмах одной стороны — ветвь «Y». Перекрёст задаётся порядком: А «1-6», В «3, 1, 2, 4, 5, 6» → 1→3, 2→1,
   *  3→2… Жилы с контактом только на одном разъёме — без пары, предупреждение. */
  function connections_(): { list: Connection[]; warnings: string[] } {
    const posOf = new Map(activeWires_().map((w, pos) => [w.idx, pos]));
    if (topologyOn_()) {
      const pinEnd = (at: Extract<PhysicalConnectionEnd, { kind: "pin" }>): ConnectionEnd =>
        ({ end: endKey_(epById_(at.epId)!), conn: at.conn, label: at.label, pin: at.pin });
      return { list: physicalConnections_().flatMap((c) => c.from.kind === "pin" && c.to.kind === "pin"
        ? [{ wire: c.wire, from: pinEnd(c.from), to: pinEnd(c.to), ...(c.shield ? { shield: true as const } : {}) }] : []), warnings: [] };
    }
    const list: Connection[] = [], warnings: string[] = [];
    const ordered = (["A", "B"] as Side[]).flatMap((side) => endpointsOnSide_(side));
    const end = (ep: Endpoint, pin: number): ConnectionEnd => {
      const conn = getCompById(ep.connId);
      return { end: endKey_(ep), conn: conn ? (conn.art || conn.name || "") : "", label: connLabel_(ep), pin };
    };
    activeWires_().forEach((w) => {
      const ends = ordered.filter((ep) => routedWireIdxs_(ep).includes(w.idx))
        .map((ep) => ({ ep, cores: corePinsOf_(ep, w.idx) })).filter((x) => x.cores.some((p) => p != null));
      if (ends.length < 2) return;
      const comp = getCompById(w.compId);
      const wire = comp ? (comp.art || comp.name || "") : "";
      const n = Math.max(...ends.map((x) => x.cores.length));
      // Жила кабеля в оболочке — с цветом в таблице соединений: «LiYCY 4x0,5 · белый/синий» (10.12).
      const colors = wireCores_(w) > 1 ? coreColors_(w) : [];
      // Строка и жила (`wirePos`, `unit`) — только у связей цветного кабеля в оболочке: по подписи с цветом «Построить
      // чертёж» строку не найдёт. У проводов и кабелей без цветов связь записывается как до 10.12 — конфигурация выданных
      // карт не меняется и «Пересобрать» без правок не выпускает ревизию (#1364).
      const located = colors.some(Boolean);
      let paired = 0, shared = 0, lonely = 0;
      for (let k = 0; k < n; k++) {
        const at = ends.filter((x) => x.cores[k] != null);
        // Жила только на одном разъёме — без пары (экран, заземлённый с одного конца, — не ошибка).
        if (at.length === 1 && !isShieldPos_(w, k)) lonely++;
        if (at.length < 2) continue;
        shared++;
        // Экран на контактах двух разъёмов — тоже соединение; на одном (заземлён с одного конца) — не ошибка.
        const shield = isShieldPos_(w, k);
        if (!shield) paired++;
        // Цвет — как записан у жилы (выданные карты со старым «бело-синий» — тем же текстом).
        const color = colors[k] || "";
        const name = shield ? `${wire || "Кабель"} · экран` : color ? `${wire} · ${color}` : wire;
        at.slice(1).forEach((x) => list.push({ wire: name, from: end(at[0].ep, at[0].cores[k]!), to: end(x.ep, x.cores[k]!), ...(shield ? { shield: true as const } : {}),
          ...(located ? { wirePos: posOf.get(w.idx) ?? -1, unit: k } : {}) }));
      }
      // Ни одна жила не стоит на двух разъёмах: кабель расходится по разъёмам, у каждой жилы свой контакт — пар нет и
      // сравнивать нечего (по порядку здесь ничего не связывается).
      if (!shared) return;
      const [from, ...rest] = ends;
      const count = (x: typeof from) => x.cores.filter((p, k) => p != null && !isShieldPos_(w, k)).length;
      const onRest = rest.reduce((s, x) => s + count(x), 0);
      // Жилы кабеля разведены по нескольким разъёмам стороны (А1 — жилы 1–6, А2 — 7–12 … ↔ В1…В4): первый разъём держит
      // не все жилы, и сравнивать с ним нечего. Предупреждение — только когда у какой-то жилы действительно нет пары (b10, 17.12).
      if (lonely > 0 && (paired !== count(from) || paired < Math.max(...ends.map(count)))) {
        warnings.push(`${wire || "Провод"}: на ${endName_(from.ep)} ${count(from)} конт., на ${rest.map((x) => endName_(x.ep)).join(" + ")} ${onRest} — ` +
          `соединения по порядку только для ${paired}.`);
      }
    });
    return { list, warnings };
  }

  // ── Списки состава ──
  function bomLists() {
    const terms = getByTypes(TERMINAL_TYPES_);
    comps().forEach((c) => { if (!terms.includes(c) && isKlemmaRow_(c) && findTerRecord_(c.art)) terms.push(c); });
    const conns = getByTypes(["соед", "conn", "разъ", "корпус", "housing"]);
    comps().forEach((c) => {
      if (!conns.includes(c) && /banana|банан|^\s*(?:нк|пм)\s*\d|^\s*(?:плата|печатная плата|pcb)(?![a-zа-я])/i.test(`${c.art || ""} ${c.name || ""}`)) conns.push(c);
      if (!conns.includes(c) && DIODE_RE_.test(`${c.art || ""} ${c.name || ""}`)) conns.push(c);
    });
    comps().forEach((c) => { if (!terms.includes(c) && isLugComp_(c)) terms.push(c); });
    return { terms, conns };
  }

  function wireComps_() {
    const byType = getByTypes(["провод", "wire", "кабель", "cable"]);
    const looksWire = (c: Comp) => /u\/?utp|f\/?utp|awg|мм2|мм²|\dx\d+x\d|пвам|мгтф|кабель|провод/i.test(`${c.art || ""} ${c.name || ""}`);
    // Наконечник — не провод (13.12.2026: «ПМ 2.5-6» с типом «Наконечник кабельный» попал в слот провода — «кабель» в типе).
    return comps().filter((c) => (byType.includes(c) || (looksWire(c) && !/^маркир/i.test(c.type || ""))) && !isLugConn_(c));
  }

  /** Запись БД.ПРОВ позиции состава: марка совпадает с артикулом или наименованием (без регистра, пробелов, точек),
   *  иначе самая длинная марка, входящая в артикул/наименование (не короче 4 знаков). */
  const cableRecCache_ = new Map<string, { rec: CableRec | null; similar: string[] }>();
  function cableLookup_(c: Comp | null) {
    if (!c || !(D.cableRecords || []).length) return { rec: null, similar: [] as string[] };
    if (cableRecCache_.has(c.id)) return cableRecCache_.get(c.id)!;
    const found = lookupCableRec(D.cableRecords || [], [c.art, c.name]);
    cableRecCache_.set(c.id, found);
    return found;
  }
  function cableRecOf_(c: Comp | null): CableRec | null { return cableLookup_(c).rec; }
  /** Строки БД.ПРОВ, чья марка только добавляет слова к названию позиции (14.12.2026: как «похожая строка» в ЭТК); значения из них не берутся. */
  const cableSimilarOf_ = (c: Comp | null): string[] => cableLookup_(c).similar;
  const wireRec_ = (w: WireEntry) => cableRecOf_(w.compId ? getCompById(w.compId) : null);
  /** Жил в кабеле: заданное в строке «Кабели», иначе из наименования («4x0,5»), иначе «Число жил» записи БД.ПРОВ. */
  function wireCores_(w: WireEntry) {
    if (w.cores) return w.cores;
    const c = w.compId ? getCompById(w.compId) : null;
    if (!c) return 1;
    // Список БД.ПРОВ решает: монтажный — одна жила, многожильный/LAN — «Число жил» записи (владелец 26.10).
    const rec = cableRecOf_(c);
    if (rec?.kind === "wire") return 1;
    if ((rec?.kind === "multi" || rec?.kind === "lan") && rec.cores > 1) return rec.cores;
    const byName = cableCoresFromName_(`${c.name || ""} ${c.art || ""}`);
    if (byName > 1) return byName;
    return rec && rec.cores > 1 ? rec.cores : byName;
  }
  /** Кабель в оболочке, у которого жилы зачищает своя операция. Коаксиал — нет: оболочку, оплётку и диэлектрик снимает одна резка на роторе. */
  const coresApart_ = (w: WireEntry) => isJacketedCable_(w) && !isCoaxWire_(w);
  /** Паяный USB-разъём, к которому идёт такой кабель: засев даёт концу 15 / 10 мм оболочки и «3–4 мм» жил (владелец 26.10; seedUsbStrip_). */
  const usbEnd_ = (e: Endpoint) => e.method === "solder" && !!e.connId && /^SDR_USB_/.test(e.sdrTmpl || "")
    && activeWires_().some((w) => coresApart_(w) && routedWireIdxs_(e).includes(w.idx));
  /** Операция «Зачистка жил» разъёма и её карта: USB под пайку — своя «Разделка» (STRIP_CABLE_usb_2.0 / _3.2: кабель под пайку готовит человек),
   *  остальные — полуавтомат STRIP_WIRE. На физической схеме у каждого кабеля и конца своя операция (topologyCoreCard_). */
  const coreStripCard_ = (e: Endpoint) => {
    const routed = routedWireIdxs_(e), cable = activeWires_().find((w) => coresApart_(w) && routed.includes(w.idx));
    const usb3 = /_3\.2$/.test(e.sdrTmpl || "") || stripCableTmpl_(getCompById(cable?.compId)) === "STRIP_CABLE_usb_3.2";
    return { type: "stripCable", opKey: "stripCores" + e.side + endpointOrdinal_(e), cat: "Разделка",
      tmplHint: e.method === "solder" && /^SDR_USB_/.test(e.sdrTmpl || "") ? `STRIP_CABLE_usb_${usb3 ? "3.2" : "2.0"}` : STRIP_WIRE_CODE_ };
  };
  const topologyCoreCard_ = (e: Endpoint, w: WireEntry, side: Side) => ({ type: "stripCable", opKey: `cable.${w.idx}.${side}.cores.${e.id}`, cat: "Разделка", tmplHint: STRIP_WIRE_CODE_ });
  /** Карты всех операций, которые зачищают жилы у этого паяного разъёма. */
  const coreStripCards_ = (e: Endpoint) => (!topologyOn_() ? [coreStripCard_(e)] : activeWires_().filter(coresApart_)
    .flatMap((w) => (["A", "B"] as Side[]).filter((side) => physicalPinsAt_(e, w).some((p) => p.end.side === side)).map((side) => topologyCoreCard_(e, w, side))));
  /** Резка берёт у USB-кабеля только оболочку (роторный станок), а жилы ВСЕХ проводов конца зачищает своя операция. Без роторного станка, у отдельного провода и у
   *  коаксиала на том же разъёме ту же длину снимает станок резки — ему нужно одно число. */
  const usbApart_ = (e: Endpoint) => S.rotor && usbEnd_(e) && activeWires_().every((w) => coresApart_(w) || !routedWireIdxs_(e).includes(w.idx));
  /** Зачистка этого конца — вправе быть диапазоном: свою операцию делает человек. С картой STRIP_WIRE её делает полуавтомат — ему тоже нужно одно число. */
  const usbCores_ = (e: Endpoint) => usbApart_(e) && coreStripCards_(e).some((card) => !stripsByMachine_(card));
  /** Зачистка паяного конца, как её показывает поле и печатает операция: человеку — диапазон записью засева, как бы его ни набрали (владелец 26.10: «3–4 мм»),
   *  станку (`byMachine`) — большее из него, как в резах 07.12 («5–6» под наконечник → 6): 4 мм — в тех же «3–4 мм» владельца. */
  const solderStripText_ = (e: Endpoint, byMachine = false) => {
    const range = usbEnd_(e) ? numberRange_(e.solderStrip) : "";
    return !range ? e.solderStrip || "" : usbCores_(e) && !byMachine ? range : range.split("–")[1];
  };
  const solderStripMm_ = (e: Endpoint, byMachine = false) => solderStripText_(e, byMachine).trim() || DEFAULT_LEN_MM_;
  /** Та же зачистка, какой её печатала операция, пока диапазон доставался и полуавтомату (OpSpec.was). */
  const solderStripWas_ = (e: Endpoint) => (usbApart_(e) && numberRange_(e.solderStrip)) || solderStripMm_(e);
  /** Коаксиальный кабель (G4, правила 3): запись в списке «Коаксиальные» БД.ПРОВ или марка «РК 50-…», «RG…» в составе.
   *  По этим правилам он — кабель в оболочке с экраном (оплёткой): резка с разделкой на роторе, оплётка своей операцией. */
  function isCoaxWire_(w: WireEntry) {
    if (!groupRules_()) return false;
    const c = w.compId ? getCompById(w.compId) : null;
    if (!c || topologyOn_()) return false;
    const kind = cableRecOf_(c)?.kind;
    if (!(kind === "coax" || (kind !== "multi" && kind !== "lan" && COAX_MARK_RE_.test(`${c.name || ""} ${c.art || ""}`)))) return false;
    // Только коаксиал, который хоть одним концом паяют (ревью #1499): с обжимными ВЧ-разъёмами на обоих концах он режется
    // как раньше. У конца под обжим — прежние правила провода (jacketedAt_).
    return S.endpoints.some((e) => e.method === "solder" && !!e.connId && routedWireIdxs_(e).includes(w.idx));
  }
  /** Кабель в оболочке у этого конца: коаксиал — только у конца под пайку, у обжимного конца он — провод, как раньше. */
  const jacketedAt_ = (e: Endpoint, w: WireEntry) => isJacketedCable_(w) && !(isCoaxWire_(w) && e.method !== "solder");
  const wireScreened_ = (w: WireEntry) => {
    const c = w.compId ? getCompById(w.compId) : null;
    return isCoaxWire_(w) || cableScreened_(cableRecOf_(c)) || (!!c && /экран|shield|sheld|\b(?:S|SF|F)\/?[UF]TP\b|-C[YD]\b/i.test(`${c.name || ""} ${c.art || ""}`));
  };
  /** Кабель по стилю UL AWM 2xxx, у которого нет записи БД.ПРОВ с «Число жил» (запись решает сама). */
  function isUlMulticore_(c: Comp | null) {
    return !!c && UL_MULTICORE_RE_.test(`${c.name || ""} ${c.art || ""}`) && !((cableRecOf_(c)?.cores || 0) > 0);
  }
  function isJacketedCable_(w: WireEntry) {
    if (wireCores_(w) > 1 || isCoaxWire_(w)) return true;
    const c = w.compId ? getCompById(w.compId) : null;
    const kind = cableRecOf_(c)?.kind;
    if (kind === "multi" || kind === "lan") return true;
    if (kind === "wire") return false;
    return !!c && (JACKETED_RE_.test(`${c.name || ""} ${c.art || ""}`) || isUlMulticore_(c));
  }
  /** Жил в строке «Кабели» всего: кабелей × жил (провод без оболочки — одна жила на штуку). */
  const unitCount_ = (w: WireEntry) => Math.max(1, Math.round(Number(w.qty) || 1)) * Math.max(1, wireCores_(w) || 1);
  /** Цвета жил одного кабеля из справочника: «Цвета жил» записи (по порядку, сколько задано), иначе старое «Цвета» —
   *  когда их столько же, сколько жил (у монтажного провода «Цвета» — какие бывают, у многожильного — цвет оболочки).
   *  Длина — жил в кабеле, "" — в справочнике нет. */
  function refCoreColors_(w: WireEntry): string[] {
    const per = Math.max(1, wireCores_(w));
    const rec = per > 1 ? wireRec_(w) : null;
    const own = rec?.coreColors?.length ? rec.coreColors : rec && rec.colors.length === per ? rec.colors : [];
    return Array.from({ length: per }, (_, k) => own[k] || "");
  }
  /** Цвета жил по порядку: выбранный для этой КБ (на палитре или схемой), иначе из справочника (refCoreColors_).
   *  "" — цвет из наименования. */
  function coreColors_(w: WireEntry): string[] {
    const n = unitCount_(w), per = Math.max(1, wireCores_(w));
    const fromRec = refCoreColors_(w);
    return Array.from({ length: n }, (_, k) => w.coreColors?.[k] || fromRec[k % per] || "");
  }
  /** Жилы кабелей в оболочке без цвета: «кабель 2 (LiYCY 4x0,5): цвета жил заданы 2 из 4». ЭТК с «?» молча не строится.
   *  Название, которого нет в палитре и среди своих цветов карты (опечатка «белй»), — цвет НЕ задан: такую жилу не
   *  нарисовать. Цветов в «Цвета жил» справочника больше, чем жил, — лишние не взяты, об этом тоже предупреждение. */
  function coreColorWarnings_(): string[] {
    return activeWires_().flatMap((w, n) => {
      const per = wireCores_(w);
      if (per <= 1 || allRjEndpoints_()) return [];
      const colors = coreColors_(w).slice(0, per), set = colors.filter(coreColorKnown).length;
      const c = getCompById(w.compId);
      const head = `Кабель ${n + 1}${c ? ` (${c.art || c.name})` : ""}`;
      const unknown = [...new Set(colors.filter((color) => color && !coreColorKnown(color)))];
      const extra = (wireRec_(w)?.coreColors?.length ?? 0) - per;
      return [
        ...(set < per ? [`${head}: цвета жил заданы ${set} из ${per}${unknown.length ? ` (нет такого цвета: ${unknown.map((x) => `«${x}»`).join(", ")})` : ""} — задайте их в строке «Кабели» («Цвета жил»).`] : []),
        ...(extra > 0 ? [`${head}: в справочнике «Цвета жил» ${per + extra} цв., а жил ${per} — лишние ${extra} не взяты; поправьте запись кабеля в «База данных».`] : []),
      ];
    });
  }
  /** Контакты жил провода `idx` у разъёма: k-я — контакт k-й жилы или null (после жил — экраны, shieldCount_). */
  const corePinsOf_ = (ep: Endpoint, idx: number) => parseCorePins_(ep.pins?.[idx]);
  /** Экранов у строки «Кабели»: у экранированного кабеля в оболочке — по одному на кабель. Экран (дренаж) можно завести
   *  на контакт, как жилу: в строке распиновки он стоит после всех жил — позиция unitCount_ + номер кабеля. */
  const shieldCount_ = (w: WireEntry) => (isJacketedCable_(w) && wireScreened_(w) ? Math.max(1, Math.round(Number(w.qty) || 1)) : 0);
  const isShieldPos_ = (w: WireEntry, k: number) => k >= unitCount_(w) && k < unitCount_(w) + shieldCount_(w);
  /** Жил провода, которые приходят на разъём: по распиновке — сколько жил с контактом здесь (экран не в счёт);
   *  распиновки у разъёма нет — все жилы (кабелей × жил), как раньше. */
  function endUnits_(ep: Endpoint, w: WireEntry) {
    if (topologyOn_()) return physicalPinsAt_(ep, w).filter((p) => !isShieldPos_(w, p.end.unit)).length;
    const pinned = corePinsOf_(ep, w.idx).filter((p, k) => p != null && !isShieldPos_(w, k)).length;
    return pinned || unitCount_(w);
  }
  /** Контакты экранов провода у разъёма (экран, заведённый на контакт, — ещё один терминал или ещё одна пайка). */
  // Оплётки списком «на контакты» (shieldBundle_) главнее экранов в распиновке этого разъёма: иначе оплётки считались бы
  // ещё и проводами пайки (ревью #1499).
  const shieldPinsAt_ = (ep: Endpoint, w: WireEntry) => shieldBundle_(ep) ? [] : topologyOn_()
    ? physicalPinsAt_(ep, w).filter((p) => isShieldPos_(w, p.end.unit)).map((p) => p.pin)
    : corePinsOf_(ep, w.idx).flatMap((p, k) => (p != null && isShieldPos_(w, k) ? [p] : []));
  /** Контакты жил провода у разъёма, без экранов. */
  const wirePinsAt_ = (ep: Endpoint, w: WireEntry) => topologyOn_() ? physicalPinsAt_(ep, w).filter((p) => !isShieldPos_(w, p.end.unit)).map((p) => p.pin)
    : corePinsOf_(ep, w.idx).filter((p, k): p is number => p != null && !isShieldPos_(w, k));
  /** Провода обжимного конца строками, как в карте: сколько жил здесь и их контакты; экран на контакте — своей строкой. */
  function contactRows_(ep: Endpoint): Array<{ name: string; count: number; pins: number[] }> {
    const routed = new Set(routedWireIdxs_(ep)), here = activeWires_().filter((w) => routed.has(w.idx));
    const nameOf = (w: WireEntry) => { const c = getCompById(w.compId); return c?.art || c?.name || ""; };
    return [
      ...here.map((w) => ({ name: nameOf(w), count: endUnits_(ep, w), pins: wirePinsAt_(ep, w) })).filter((row) => row.count > 0),
      ...here.map((w) => ({ name: `Экран ${nameOf(w) || "кабеля"}`, pins: shieldPinsAt_(ep, w) })).filter((row) => row.pins.length).map((row) => ({ ...row, count: row.pins.length })),
    ];
  }
  /** Кто с кем в одном контакте обжимного разъёма — по проводам, теми же строками, что уйдут в карту (routedDetail_): сколько жил провода здесь и их контакты, экран на контакте — своей строкой;
   *  `per` — проводов в каждом контакте («двойной обжим»), `doubled` — контакты, отмеченные двойными. Каждый провод в своём контакте — null. Кабель, от которого сюда пришёл один экран (в карте у
   *  него «жил 0»), здесь не провод: его строка — экран. */
  function sharedContacts_(ep: Endpoint): { wires: string[]; contacts: Array<{ count: number; contacts: string[] }>; per: number; doubled: string[] } | null {
    const rows = contactRows_(ep);
    const doubled = ep.double ? [] : epDoublePins_(ep), named = rows.flatMap((row) => row.pins);
    if (!ep.double && !doubled.length && new Set(named).size === named.length) return null;
    return { wires: rows.map((row) => row.name), contacts: rows.map((row) => ({ count: row.count, contacts: row.pins.map(String) })), per: ep.double ? epPer_(ep) : 1, doubled: doubled.map(String) };
  }
  /** Строка «Кабели» — силовой провод от 1,0 мм². */
  function powerWire_(w: WireEntry): boolean {
    const c = getCompById(w.compId), text = c ? c.art || c.name || "" : "";
    const mm = /(\d+(?:[.,]\d+)?)\s*мм/.exec(text);
    const m = mm ?? (/AWG/i.test(text) ? null : /(?<![\p{L}\d_,.])(\d+(?:[.,]\d+)?)(?![\p{L}\d_,.])/u.exec(text));
    return (m ? Number(m[1].replace(",", ".")) : 0) >= 1;
  }
  /** Силовая пара (один-два провода от 1,0 мм²): полярность — цветом провода, номеров гнёзд карта не ждёт (как на сервере). */
  const powerPair_ = (wires: WireEntry[]) => wires.length > 0 && wires.length <= 2 && wires.every(powerWire_);
  /** Чего в разводке не хватает: провод, который никуда не идёт, и двойной обжим с одним проводом. Только показать и спросить — на сборку не влияет.
   *  Провод — штука строки «Кабели»: у кабеля в оболочке — кабель целиком (не задействованную жилу карта называет сама: «подрезать и изолировать»). Конец в сростке, хвост и наконечник — место
   *  провода; разъём, где номеров гнёзд не ждут (RJ, один провод, силовая пара), — тоже. Ни одного контакта в схеме — её ещё не заполняли, это говорит «Распиновка не проверена». */
  function wiringGaps_(): WiringGaps {
    if (S.tab !== "inter" && S.tab !== "complex") return { loose: [], singles: [] };
    const active = activeWires_();
    const placeOf = (w: WireEntry, unit: number): "pin" | "other" | "" => {
      if (!isComplex_()) return S.endpoints.some((ep) => corePinsOf_(ep, w.idx)[unit] != null) ? "pin" : "";
      const kinds = (["A", "B"] as Side[]).map((side) => (endJoined(S, w.idx, unit, side) ? "splice" : physicalAt_({ idx: w.idx, unit, side }).kind));
      return kinds.includes("pin") ? "pin" : kinds.some((kind) => kind !== "free") ? "other" : "";
    };
    const unnumbered = S.endpoints.filter((ep) => {
      const routed = new Set(routedWireIdxs_(ep)), here = active.filter((w) => routed.has(w.idx));
      if (here.some((w) => wirePinsAt_(ep, w).length)) return false;
      return isRjEndpoint_(ep) || here.reduce((sum, w) => sum + unitCount_(w), 0) <= 1 || powerPair_(here);
    });
    let pinned = false;
    const loose = active.flatMap((w, pos) => {
      const cores = Math.max(1, wireCores_(w)), units = unitCount_(w), nums: string[] = [];
      for (let from = 0; from < units; from += cores) {
        const places = Array.from({ length: Math.min(cores, units - from) }, (_, k) => placeOf(w, from + k));
        if (places.includes("pin")) pinned = true;
        if (places.every((place) => !place)) nums.push(units <= cores ? `${pos + 1}` : cores > 1 ? `${pos + 1}.${from + 1}–${pos + 1}.${from + cores}` : `${pos + 1}.${from + 1}`);
      }
      const comp = getCompById(w.compId);
      return nums.length && !unnumbered.some((ep) => routedWireIdxs_(ep).includes(w.idx)) ? [{ idx: w.idx, nums, name: comp?.art || comp?.name || "" }] : [];
    });
    const singles = S.endpoints.flatMap((ep) => {
      const doubled = ep.double ? [] : epDoublePins_(ep);
      if (ep.method !== "crimp" || !ep.termId || (!ep.double && !doubled.length)) return [];
      const rows = contactRows_(ep), named = rows.flatMap((row) => row.pins), wires = rows.reduce((sum, row) => sum + row.count, 0);
      const per = ep.double ? epPer_(ep) : 2, conn = getCompById(ep.connId);
      const head = { epId: ep.id, end: endName_(ep), conn: conn ? conn.art || conn.name || "" : "", per, wires };
      // Контакт назван не у всех проводов: кто из них второй в контакте — неизвестно, известно только число.
      if (named.length < wires) return ep.double && wires % per === 1 ? [{ ...head, contacts: [] }] : [];
      const contacts = [...new Set(named)].filter((pin) => (ep.double || doubled.includes(pin)) && named.filter((p) => p === pin).length === 1).sort((a, b) => a - b);
      const paired = ep.double ? new Set(named).size - contacts.length : 0;
      return contacts.length ? [{ ...head, contacts, ...(paired ? { paired } : {}) }] : [];
    });
    return { loose: pinned ? loose : [], singles };
  }
  /** Концы кабелей в оболочке на стороне: разъёмы стороны, куда идут жилы кабеля (по порядку), экранирован ли он,
   *  незадействованные на этой стороне жилы (номера с 0) — когда распиновка задана на всех его разъёмах стороны — и
   *  экраны, заведённые на контакт (разъём и контакт). */
  function cableEnds_(side: Side) {
    return activeWires_().filter(isJacketedCable_).flatMap((w) => {
      // Коаксиал — только у разъёмов под пайку (у обжимного ВЧ-разъёма ни разделки, ни скрутки экрана).
      const eps = topologyOn_() ? S.endpoints.filter((ep) => physicalPinsAt_(ep, w).some((p) => p.end.side === side))
        : endpointsOnSide_(side).filter((ep) => routedWireIdxs_(ep).includes(w.idx) && jacketedAt_(ep, w));
      if (!eps.length) return [];
      const lists = eps.map((ep) => topologyOn_() ? Array.from({ length: unitCount_(w) + shieldCount_(w) }, (_, unit) => {
        const at = physicalAt_({ idx: w.idx, unit, side });
        return at.kind === "pin" && at.epId === ep.id ? at.pin : null;
      }) : corePinsOf_(ep, w.idx));
      const unused = lists.every((list) => list.some((p, k) => p != null && !isShieldPos_(w, k)))
        ? Array.from({ length: unitCount_(w) }, (_, k) => k).filter((k) => lists.every((list) => list[k] == null)
          && (!topologyOn_() || (!physicalOverride_({ idx: w.idx, unit: k, side }) && !endJoined(S, w.idx, k, side)))) : [];
      const shieldPins = eps.flatMap((ep) => (topologyOn_() ? physicalPinsAt_(ep, w).filter((p) => p.end.side === side && isShieldPos_(w, p.end.unit)).map((p) => p.pin)
        : shieldPinsAt_(ep, w)).map((pin) => ({ ep, pin })));
      return [{ w, eps, screened: wireScreened_(w), unused, shields: shieldCount_(w), shieldPins }];
    });
  }
  /** Экраны «на корпус» (WireEntry.shieldTo, выбор в распиновке): на каждой стороне — корпус первого разъёма, куда идут
   *  жилы кабеля, если экран там не заведён на контакт. Те же концы, что у операции «Скрутка экрана в вывод на корпус».
   *  Кабель ×N — строка на каждый кабель. В физической топологии «Сложной сборки» не строится (там свои отрезки). */
  function shieldCaseLinks_(): CaseLink[] {
    if (topologyOn_()) return [];
    const posOf = new Map(activeWires_().map((w, pos) => [w.idx, pos]));
    return (["A", "B"] as Side[]).flatMap((side) => cableEnds_(side)
      .filter((x) => x.screened && x.w.shieldTo === "case" && !x.shieldPins.length && x.shields > 0)
      .flatMap((x) => {
        const ep = x.eps[0], comp = getCompById(x.w.compId), conn = ep.connId ? getCompById(ep.connId) : null;
        const wire = `${comp ? comp.art || comp.name || "Кабель" : "Кабель"} · экран`;
        const to = { end: endKey_(ep), conn: conn ? conn.art || conn.name || "" : "", label: connLabel_(ep) };
        return Array.from({ length: x.shields }, (_, c) => ({ wire, wirePos: posOf.get(x.w.idx) ?? -1, unit: unitCount_(x.w) + c, to }));
      }));
  }
  const isRjEndpoint_ = (e: Endpoint) => { const c = e.connId ? getCompById(e.connId) : null; return !!c && isRjConn_(c); };
  const allRjEndpoints_ = () => S.endpoints.length > 0 && S.endpoints.every(isRjEndpoint_);
  function rjCableCat_() {
    const s = comps().map((c) => `${c.name || ""} ${c.art || ""}`).join(" ");
    return /cat\s*[678]/i.test(s) ? "cat6/7" : "cat5";
  }
  function bomTut_() {
    const all = comps().filter((c) => {
      const s = `${c.type || ""} ${c.name || ""} ${c.art || ""}`;
      return /тут|ттк|термоусад|трубк|shrink/i.test(s) && !notShrink_(s);
    });
    const plain = all.filter((c) => !/ттк/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`));
    return plain[0] || all[0] || null;
  }
  /** Трубки состава для ТУТ на чашки паяльного разъёма: ТУТ (ТТК — только если ТУТ нет), как bomTut_. */
  function solderTutCandidates_(): Comp[] {
    const all = comps().filter((c) => {
      const s = `${c.type || ""} ${c.name || ""} ${c.art || ""}`;
      return /тут|ттк|термоусад|трубк|shrink/i.test(s) && !notShrink_(s);
    });
    const plain = all.filter((c) => !/ттк/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`));
    return plain.length ? plain : all;
  }
  /** Провода по чашкам паяльного разъёма: контакт → провода (строки «Кабели»), без концов, чья чашка закрыта трубкой «по месту». */
  function cupWires_(ep: Endpoint, replaced: Set<string> = new Set()): Map<number, WireEntry[]> {
    const routed = new Set(routedWireIdxs_(ep));
    const out = new Map<number, WireEntry[]>();
    // Оплётки списком «на контакты» (shieldBundle_): экраны в распиновке этого разъёма в чашки не считаются (ревью #1499).
    const bundled = !!shieldBundle_(ep);
    activeWires_().filter((w) => routed.has(w.idx)).forEach((w) => {
      const pins = topologyOn_() ? physicalPinsAt_(ep, w).filter((p) => !replaced.has(wireEndKey(p.end))).map((p) => p.pin)
        : corePinsOf_(ep, w.idx).filter((p, k): p is number => p != null && !(bundled && isShieldPos_(w, k)));
      pins.forEach((pin) => out.set(pin, [...(out.get(pin) || []), w]));
    });
    return out;
  }
  /** Ø изоляции проводов, что приходят на разъём (в чашки), мм: самый толстый, самый тонкий и провода, чей Ø не известен.
   *  Кабель в оболочке — в чашки идут его жилы, а Ø жил в базах нет: он не известен (не наружный Ø оболочки — 1462, U/UTP
   *  Cat5e Ø 5,6 давал ТУТ 8/4 на жилы 0,6 мм). */
  function epWireDia_(ep: Endpoint): { max: number; min: number; unknown: string[] } {
    const routed = new Set(routedWireIdxs_(ep));
    const known: number[] = [], unknown: string[] = [];
    activeWires_().filter((w) => routed.has(w.idx)).forEach((w) => {
      const c = getCompById(w.compId);
      const name = c ? c.art || c.name || "" : "провод";
      const dia = !c ? 0 : isJacketedCable_(w) || wireCores_(w) > 1 ? 0 : compWireDia_(c).dia || cableRecOf_(c)?.od || 0;
      if (dia > 0) known.push(dia); else if (!unknown.includes(name)) unknown.push(isJacketedCable_(w) || wireCores_(w) > 1 ? `жил ${name}` : name);
    });
    // Два провода в одной чашке (1462): трубка одна на чашку — она должна налезть на пучок из обоих (Ø — сумма Ø проводов).
    const diaOf = (w: WireEntry) => { const c = getCompById(w.compId); return !c || isJacketedCable_(w) || wireCores_(w) > 1 ? 0 : compWireDia_(c).dia || cableRecOf_(c)?.od || 0; };
    const bundles = [...cupWires_(ep).values()].filter((list) => list.length > 1).map((list) => list.reduce((sum, w) => sum + diaOf(w), 0));
    return { max: Math.max(0, ...known, ...bundles), min: known.length ? Math.min(...known) : 0, unknown };
  }
  /** ТУТ на чашки разъёма (b6, 17.12; на 389К.3 бралась первая ТУТ состава — 16/8 вместо 2/1). Правила до 17.12 (сборка без
   *  отметки `genRules`, не тронутая технологом) — первая ТУТ состава, как было (пересборка без правок — та же карта).
   *  Новые правила: выбранная технологом у разъёма, если это ТУТ состава (иначе — вопрос); иначе единственная ТУТ состава;
   *  иначе та, что налезает на самый толстый провод и садится на него (Ø до усадки ≥ Ø, после — ≤). Подходят несколько, не
   *  подходит ни одна, Ø не известен или трубка не держит самый тонкий провод — `note`, вопрос технологу: молча не выбирается.
   *  Размер чашки в базах не хранится — только Ø провода. */
  function solderTutPick_(ep: Endpoint): { comp: Comp | null; note: string; options: Comp[] } {
    const options = solderTutCandidates_();
    if (!newRules_()) return { comp: bomTut_(), note: "", options };
    const name = (c: Comp | null) => (c ? c.art || c.name || "" : "");
    const mm = (v: number) => String(Math.round(v * 100) / 100).replace(".", ",");
    let ownNote = "";
    if (ep.tutMat) {
      const own = getCompById(ep.tutMat);
      if (own && options.includes(own)) return { comp: own, note: "", options };
      ownNote = own ? `выбранная «${name(own)}» — не ТУТ состава; ` : "выбранной трубки нет в составе; ";
    }
    if (options.length <= 1) return { comp: options[0] || null, note: ownNote ? `${ownNote}взята ${name(options[0] || null) || "—"}` : "", options };
    const first = bomTut_();
    const dia = epWireDia_(ep);
    if (dia.unknown.length || !(dia.max > 0)) {
      return { comp: first, note: `${ownNote}Ø ${dia.unknown.length ? dia.unknown.join(", ") : "провода"} не известен — взята ${name(first)}, в составе ещё ${options.filter((c) => c !== first).map(name).join(", ")}`, options };
    }
    const sizeOf = (c: Comp) => markTubeSize(`${c.art || ""} ${c.name || ""}`) || markTubeSize(c.name || "");
    const fit = options.filter((c) => { const size = sizeOf(c); return !!size && size.before >= dia.max - 1e-9 && size.after <= dia.max + 1e-9; });
    const thin = (c: Comp | null) => { const size = c ? sizeOf(c) : null; return size && dia.min < dia.max && size.after > dia.min + 1e-9 ? `; на тонком проводе Ø ${mm(dia.min)} мм ${name(c)} не держит (после усадки ${mm(size.after)} мм)` : ""; };
    if (fit.length === 1) { const note = `${ownNote}${thin(fit[0])}`.replace(/^; /, ""); return { comp: fit[0], note, options }; }
    if (!fit.length) return { comp: first, note: `${ownNote}ни одна ТУТ состава не садится на провод Ø ${mm(dia.max)} мм — взята ${name(first)}`, options };
    const picked = first && fit.includes(first) ? first : fit[0];
    return { comp: picked, note: `${ownNote}на провод Ø ${mm(dia.max)} мм подходят ${fit.map(name).join(", ")} — взята ${name(picked)}${thin(picked)}`, options };
  }
  const solderTutOf_ = (ep: Endpoint) => solderTutPick_(ep).comp;
  /** Трубки на чашках всех паяльных разъёмов с «ТУТ на каждый провод». */
  const solderTuts_ = () => [...new Set(S.endpoints.filter((e) => e.method === "solder" && !e.tutOff).map(solderTutOf_).filter((c): c is Comp => !!c))];
  /** Вопросы технологу по ТУТ на чашки: «ТУТ на чашки X9: … — выберите трубку у разъёма». */
  function solderTutWarnings_(): string[] {
    if (S.tab !== "inter" && S.tab !== "complex") return [];
    return S.endpoints.filter((e) => e.method === "solder" && !e.tutOff && !!e.connId).flatMap((e) => {
      const { note } = solderTutPick_(e);
      return note ? [`ТУТ на чашки ${epName_(e)}: ${note}. Выберите трубку у разъёма.`] : [];
    });
  }
  /** Строки листа, годные в термоусадку поверх разъёма: ТТК и ТУТ (без защитных трубок). */
  function shrinkCandidates_() {
    return comps().filter((c) => /тут|ттк|термоусад|shrink/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`)
      && !notShrink_(`${c.type || ""} ${c.name || ""} ${c.art || ""}`));
  }
  const tubeDia_ = (c: Comp) => { const m = /(\d+(?:[.,]\d+)?)\s*\/\s*\d/.exec(`${c.name || ""} ${c.art || ""}`); return m ? parseDecimal_(m[1]) : 99; };
  const byTubeDia_ = (list: Comp[]) => list.slice().sort((a, b) => tubeDia_(a) - tubeDia_(b));
  const isGlueSleeve_ = (c: Comp) => /ттк|клеев/i.test(`${c.name || ""} ${c.art || ""}`);
  function defaultShrinkComp_() {
    const all = shrinkCandidates_();
    return all.find(isGlueSleeve_) || all[0] || null;
  }
  /** Рукав поверх разъёма этого конца или null, если опция выключена или в листе нет ТУТ/ТТК. */
  function shrinkOf_(e: Endpoint): { comp: Comp; len: string } | null {
    if (!e.shrinkOn || !e.connId) return null;
    const comp = (e.shrinkMat ? getCompById(e.shrinkMat) : null) || defaultShrinkComp_();
    return comp ? { comp, len: (e.shrinkLen || "").trim() || SHRINK_LEN_MM_ } : null;
  }
  /** Трубка на место разделки по умолчанию: ТУТ состава (на срез оболочки клеевая не нужна), иначе ТТК. */
  function defaultJacketShrinkComp_() {
    const all = shrinkCandidates_();
    return all.find((c) => !isGlueSleeve_(c)) || all[0] || null;
  }
  /** «Термоусадка на срез оболочки» кабеля: своё поле строки «Кабели», иначе — по сторонам старой формы; не кабель в
   *  оболочке или нигде не включена — null. */
  function cableJacketShrink_(w: WireEntry): CableJacketShrink | null {
    if (!isJacketedCable_(w)) return null;
    if (w.jacketShrink) return w.jacketShrink;
    const old = S.jacketShrink;
    if (!old?.A?.on && !old?.B?.on) return null;
    const first = old.A?.on ? old.A : old.B!;
    return { A: !!old.A?.on, B: !!old.B?.on, mat: first.mat || "", len: first.len || "" };
  }
  /** Трубки на срез оболочки по сторонам: сторона, трубка, длина отрезка и отрезков на изделие (по трубке на каждый кабель
   *  стороны). Кабели с одной трубкой и длиной на стороне — одной строкой. */
  function jacketShrinkItems_(): Array<{ side: Side; comp: Comp; len: string; count: number }> {
    const out: Array<{ side: Side; comp: Comp; len: string; count: number }> = [];
    (["A", "B"] as Side[]).forEach((side) => cableEnds_(side).forEach(({ w }) => {
      const own = w.jacketShrink, old = own ? null : S.jacketShrink?.[side];
      if (own ? !own[side] : !old?.on) return;
      const mat = (own ? own.mat : old?.mat) || "", len = ((own ? own.len : old?.len) || "").trim() || JACKET_SHRINK_LEN_MM_;
      const comp = (mat ? getCompById(mat) : null) || defaultJacketShrinkComp_();
      if (!comp) return;
      const count = Math.max(1, Math.round(Number(w.qty) || 1));
      const same = out.find((x) => x.side === side && x.comp === comp && x.len === len);
      if (same) same.count += count; else out.push({ side, comp, len, count });
    }));
    return out;
  }
  /** Трубки состава, занятые другим делом (рукав поверх разъёма, ТУТ на чашки, сростки, колпачки, термоусадка на жгут):
   *  такую трубку на срез оболочки по умолчанию не ставят. */
  function busyTubes_(): Set<Comp> {
    const busy = new Set<Comp>();
    S.endpoints.forEach((e) => { const sh = shrinkOf_(e); if (sh) busy.add(sh.comp); });
    solderTuts_().forEach((t) => busy.add(t));
    const cap = capTube_(); if (cap) busy.add(cap);
    const spl = spliceEnds_() ? getCompById(S.spl.tutMat) : null; if (spl) busy.add(spl);
    if (S.hs.enabled) S.hs.rows.forEach((r) => { const c = getCompById(r.compId); if (c && (parseInt(r.cnt, 10) || 0) > 0) busy.add(c); });
    return busy;
  }
  /** Трубка на срез оболочки для новой формы: свободная ТУТ состава, иначе свободная ТТК; занято всё — null. */
  function freeJacketShrinkComp_(): Comp | null {
    const busy = busyTubes_();
    const free = shrinkCandidates_().filter((c) => !busy.has(c));
    return free.find((c) => !isGlueSleeve_(c)) || free[0] || null;
  }
  /** Корпус паяльного разъёма: строка «корпус/housing» состава или разъём с корпусом по названию (HOUSING_CONN_RE_). */
  const housingComp_ = () => comps().find((c) => /корпус|housing/i.test(`${c.type || ""} ${c.name || ""}`)) || null;
  function housingDefault_(e: Endpoint) {
    const conn = e.connId ? getCompById(e.connId) : null;
    // Правила 17.12 (G2, a7): строка «корпус» в составе включает сборку корпуса только у своего разъёма (пара по составу или
    // выбор технолога), а не у каждого паяльного конца (78 бананов КБ3 получали кожух DS1045).
    if (housingRules_()) return !!conn && (HOUSING_CONN_RE_.test(`${conn.art || ""} ${conn.name || ""}`) || housingPartsAt_(e).length > 0);
    return !!conn && (HOUSING_CONN_RE_.test(`${conn.art || ""} ${conn.name || ""}`) || !!housingComp_());
  }
  /** «Сборка корпуса после пайки» у этого конца: выбор технолога, иначе по типу разъёма. */
  const housingOn_ = (e: Endpoint) => e.method === "solder" && !!e.connId && (e.housingOn ?? housingDefault_(e));
  /** Разъём 2РМ / 2РМТ с картами 389К.3 (G2): пайка SDR_2RM и патрубок INS_housing_2RM, когда карты есть в библиотеке;
   *  только по правилам 17.12. */
  const rm2Card_ = (e: Endpoint) => isComplex_() && newRules_() && e.method === "solder" && !!rmConn_(getCompById(e.connId))
    && hasTemplateCode_(SDR_2RM_CODE_);
  /** Строки состава паяльных разъёмов (по одной на строку) — к ним генератор подбирает детали корпуса по составу. */
  const solderConnRows_ = () => [...new Set(S.endpoints.filter((e) => e.method === "solder" && e.connId).map((e) => e.connId))]
    .map((id) => getCompById(id)).filter((c): c is Comp => !!c);
  /** Детали корпуса разъёма (G2): «Сложная сборка» по правилам 17.12, «Межплатная» — по правилам 3 (G4: кожух D-Sub
   *  из состава). По прежним правилам — нет. */
  const housingRules_ = () => (isComplex_() && newRules_()) || (S.tab === "inter" && groupRules_());
  /** Детали корпуса разъёма (G2): свои или однозначная пара по составу; по прежним правилам — нет. */
  const housingPartsAt_ = (e: Endpoint) => (housingRules_() ? housingPartsOf_(e, comps(), solderConnRows_(), connRowIds_()).filter((p) => !p.blocked) : []);
  /** Строки состава — разъёмы: стоят разъёмом у какого-нибудь конца или в списке разъёмов состава; деталью корпуса не бывают.
   *  Строка типа «Корпус», которой нет ни у одного конца, — кожух / патрубок (DS1045 к DHS-78M): в список разъёмов её
   *  кладёт только тип, разъёмом она не стоит. */
  const connRowIds_ = () => new Set([...S.endpoints.map((e) => e.connId).filter(Boolean),
    ...bomLists().conns.filter((c) => !/корпус|housing/i.test(c.type || "")).map((c) => c.id)]);
  /** Сколько разъёмов берут деталь (поровну на них — строка состава на изделие). */
  const housingHolders_ = (art: string) => S.endpoints.filter((e) => e.method === "solder" && housingPartsAt_(e).some((p) => normalizeArt_(p.art) === normalizeArt_(art))).length;
  /** Кожух разъёмный — две половины, которые закрывают вокруг уже распаянного разъёма, — до пайки на кабель не надевается.
   *  По конструкции: деталь корпуса названа половинами / разъёмной — да; патрубок, втулка, гайка, муфта — нет (надевают
   *  до пайки); иначе по виду разъёма: кожух D-Sub (DB / DH / HD) — две пластмассовые половины с винтами и зажимом кабеля
   *  (так у типового кожуха D-Sub по документу изготовителя: 2 кожуха ABS, винты, зажим). */
  /** Разъём D-Sub (обычный или высокой плотности): его кожух по умолчанию — две половины (документ изготовителя серии DS1045). */
  const dsubFamily_ = (e: Endpoint) => {
    const conn = e.connId ? getCompById(e.connId) : null, card = solderCard_(e);
    return card === "SDR_DB" || card === "SDR_DH"
      || (!!conn && /\bd[-\s]?sub\b|\bdb[-\s]?\d|\bde[-\s]?9\b|\bdh[-\s]?\d|\bdhr\b/i.test(`${conn.art || ""} ${conn.name || ""}`));
  };
  /** Конструкция детали корпуса по названию: втулка, гайка, патрубок, муфта — надевают до пайки (главнее слова «разъёмный»);
   *  половины / разъёмный — ставят после пайки; не сказано — у D-Sub считается двумя половинами. null — не сказано и не D-Sub. */
  function partSplit_(e: Endpoint, part: { art: string; comp?: Comp | null }): boolean | null {
    const text = `${part.art} ${part.comp?.name || ""} ${part.comp?.title || ""}`;
    if (/патруб|втулк|гайк|муфт|backshell\s+nut/i.test(text)) return false;
    if (/половин|разъ[её]мн|split|clamshell/i.test(text)) return true;
    return dsubFamily_(e) ? true : null;
  }
  /** Кожух разъёма собирают из половин после пайки: есть деталь-половина (по названию или D-Sub по умолчанию); деталей нет —
   *  по виду разъёма (D-Sub). */
  function splitHood_(e: Endpoint): boolean {
    const parts = housingPartsAt_(e);
    return parts.length ? parts.some((x) => partSplit_(e, x) === true) : dsubFamily_(e);
  }
  /** Детали корпуса, которые надевают на кабель до пайки (правила 3): разъёмные половины — нет, втулки и гайки — да. */
  const slideOnParts_ = (e: Endpoint) => housingPartsAt_(e).filter((x) => !!x.comp && partSplit_(e, x) !== true);
  /** Карта сборки корпуса: по корпусу из состава или по разъёму (USB, GX/LP, D-Sub/DH/СНП); не подобрана — "". */
  /** Карта пайки разъёма: выбранная у конца, по артикулу (SOLDER_CONN_MAP); по правилам 3 — ещё D-Sub HD по серии. */
  function solderCard_(e: Endpoint): string {
    const conn = e.connId ? getCompById(e.connId) : null;
    if (!conn) return e.sdrTmpl || "";
    // Правила 3: D-Sub высокой плотности — SDR_DH (своя норма, тонкое жало), раньше SDR_DB по слову «D-Sub».
    // Карта, выбранная технологом (не та, что дал разбор артикула), главнее: строка проверки говорит про SDR_DH.
    const auto = detectSolderConn_(conn.art, conn.title);
    const hd = groupRules_() && (!e.sdrTmpl || e.sdrTmpl === auto) && isHdDsub_(`${conn.art || ""} ${conn.name || ""} ${conn.title || ""}`);
    const card = (hd ? "SDR_DH" : "") || e.sdrTmpl || (rm2Card_(e) ? SDR_2RM_CODE_ : "") || detectSolderConn_(conn.art, conn.title) || "";
    if (!opsRules_()) return card;
    // Правила 6: MR30 — карта MR10 / MR30 (строки слиты), GX12 — карта GX12 / GX16; разъём без своей карты — общая «Пайка разъёма».
    const mr30 = !card && /mr[\s-]*30/i.test(`${conn.art || ""} ${conn.title || ""}`) ? "SDR_MR30" : card;
    const code = survivor_(mr30);
    if (code && hasTemplateCode_(code)) return code;
    return hasOperation_(GENERAL_SOLDER_CODE_) ? GENERAL_SOLDER_CODE_ : code;
  }
  /** Правила 6: карта пайки, выбранная технологом от другого разъёма («за неимением»: XT60 для FQ14), когда общая «Пайка
   *  разъёма» уже заведена, — предупреждение; выбор технолога не меняется. */
  function borrowedSolderWarnings_(): string[] {
    if (!opsRules_() || !hasOperation_(GENERAL_SOLDER_CODE_)) return [];
    return S.endpoints.filter((e) => e.method === "solder" && !!e.sdrTmpl && !!e.connId).flatMap((e) => {
      const conn = getCompById(e.connId);
      if (!conn) return [];
      const code = String(e.sdrTmpl || "").trim(), text = `${conn.art || ""} ${conn.name || ""} ${conn.title || ""}`;
      const own = SOLDER_CONN_MAP.filter(([, c]) => c === code);
      if (!own.length || own.some(([re]) => re.test(text)) || detectSolderConn_(conn.art, conn.title) === code) return [];
      return [`Пайка ${epName_(e)} (${conn.art || conn.name}): выбрана карта ${code} другого разъёма — для разъёма без своей карты есть общая «Пайка разъёма» (${GENERAL_SOLDER_CODE_})`];
    });
  }
  function housingTmpl_(e: Endpoint) {
    const own = housingOwnTmpl_(e);
    // Правила 6: корпус разъёма без своей карты — общая строка «Монтаж корпуса разъёма», если она заведена.
    return own || !opsRules_() || !hasOperation_(GENERAL_HOUSING_CODE_) ? own : GENERAL_HOUSING_CODE_;
  }
  function housingOwnTmpl_(e: Endpoint) {
    if (rm2Card_(e) && hasTemplateCode_(HOUSING_2RM_CODE_)) return HOUSING_2RM_CODE_;
    // Правила 3: D-Sub (и высокой плотности) — кожух D-Sub.
    if (groupRules_() && e.method === "solder" && (solderCard_(e) === "SDR_DB" || solderCard_(e) === "SDR_DH")) return "INS_housing_DB/DH/СНП";
    const conn = e.connId ? getCompById(e.connId) : null, h = housingComp_();
    const s = `${h ? `${h.art || ""} ${h.name || ""}` : ""} ${conn ? `${conn.art || ""} ${conn.name || ""}` : ""}`;
    return /usb/i.test(s) ? "INS_housing_USB" : /gx|\blp[\s-]*\d/i.test(s) ? "INS_housing_GX"
      : /\bsa\d{3,4}\s*\//i.test(s) ? "INS_housing_SA"
      : /\bd[-\s]?sub\b|\bdb[-\s]?\d|\bde[-\s]?9\b|\bdh[-\s]?\d|\bdhr\b|снп/i.test(s) ? "INS_housing_DB/DH/СНП" : "";
  }
  function lugTmplHint_(art: string) {
    const s = String(art || "");
    if (!LUG_RE_.test(s)) return "";
    return lugCardCode_(lugCrimpOf(s.trim()) || "lug");
  }
  /** Код карты опрессовки наконечников вида (tcGenLugs.LUG_CRIMP_CARD) в библиотеке; нет карты — "". */
  function lugCardCode_(kind: LugCrimp) {
    const t = (D.templates || []).find((x) => LUG_CRIMP_CARD[kind].test(String(x.title || "").split("|")[0].trim()));
    return t ? String(t.title).split("|")[0].trim() : "";
  }
  function stripCableTmpl_(c: Comp | null, screened = false) {
    const s = c ? `${c.art || ""} ${c.name || ""}` : "";
    if (/usb/i.test(s)) return /usb\s*3|3[.,][0-2]/i.test(s) ? "STRIP_CABLE_usb_3.2" : "STRIP_CABLE_usb_2.0";
    const m = /\b(SF|S|F|U)\s*\/\s*(FTP|UTP)\b/i.exec(s);
    if (m) return `STRIP_${m[1].toUpperCase()}/${m[2].toUpperCase()}_ethernet`;
    if (/\bFTP\b/i.test(s)) return "STRIP_F/UTP_ethernet";
    if (screened || /экран|shield|sheld/i.test(s)) return "STRIP_CABLE_sheld";
    return "STRIP_CABLE";
  }
  const markComps_ = () => comps().filter((c) => /маркир/i.test(`${c.type || ""} ${c.name || ""}`));
  function harnessSleeveComps_() {
    const solderTut = new Set(solderTuts_());
    const connSleeves = new Set([...S.endpoints.map((e) => shrinkOf_(e)?.comp), ...jacketShrinkItems_().map((x) => x.comp)].filter(Boolean));
    return comps().filter((c) => {
      const s = `${c.type || ""} ${c.name || ""} ${c.art || ""}`;
      return !solderTut.has(c) && !connSleeves.has(c) && /ттк|тут|термоусад|трубк|shrink/i.test(s) && !notShrink_(s);
    });
  }
  const rjEndsInBom_ = () => comps().filter((c) => /^соед/i.test(c.type || "") && isRjConn_(c))
    .reduce((n, c) => n + (Number(c.qty) || 1), 0);
  /** Вид рукава слоя «до обжима» по его материалу (sleeveKindOf_ с группами БД.МАТ). */
  const sleeveKind_ = (c: Comp | null | undefined): SleeveKind => sleeveKindOf_(c, D.markMats || []);
  // Термоусадка на жгут закрепляет концы оплётки; трубку ПВХ и гофру не усаживают — они её не включают.
  const braidOn_ = () => S.wrap.enabled && S.wrap.slots.some((slot) => slot.mat && slot.kind === "braid" && sleeveKind_(getCompById(slot.mat)) === "braid"
    && !shrinkLayerComp_(getCompById(slot.mat)));
  /** Термоусадка слоем «Оплётка, рукав» (G2, 17.12): ТУТ / ТТК отрезком на ветвь (ТУТ 16/8 × 420 на каждую из 8 ветвей)
   *  или на ствол. Только «Сложная сборка» по правилам 17.12; по прежним правилам такой слой режется как оплётка. */
  const shrinkLayerComp_ = (c: Comp | null | undefined) => !!c && isComplex_() && newRules_()
    && (/^\s*(?:тут|ттк)/i.test(c.type || "") || SHRINK_WORD_RE_.test(`${c.name || ""} ${c.art || ""}`)) && !PROTECT_TUBE_RE_.test(compText_(c))
    && !pvcByName_(c);
  /** Трубка ПВХ по названию или артикулу: кембрик, ТВ-40 / ТВ-50, «ПВХ» без слова «термоусадочная» — не термоусадка, какой бы
   *  тип ни стоял в составе (ревью G2: «Трубка ТВ-50 ПВХ 8мм (кембрик)» с типом «ТУТ» шла под фен). */
  const pvcByName_ = (c: Comp) => { const t = `${c.name || ""} ${c.art || ""}`; return /кембрик|(?<![а-яёa-z])тв[\s-]*\d{2}(?!\d)/i.test(t) || (/пвх/i.test(t) && !SHRINK_WORD_RE_.test(t)); };
  const hsDefaultOn_ = (hs: Comp[], rjEnds: number) => hs.length > 0 && (braidOn_() || rjEnds > 1);

  // ── Концы, сростки, заделка ──
  function spliceSizes_() {
    if (!isComplex_() || !S.spl.enabled) return [];
    // Сростки нарисованы на схеме — размеры берутся с неё (концов в сростке, не меньше 2); набранные числа их не переопределяют.
    const drawn = (S.splices || []).filter((s) => s.ends.length >= 2);
    // Сростки ответвлений (S.branches, режим «сросток») точки на схеме не имеют — это сростки из двух проводов, идут следом.
    if (drawn.length) return [...drawn.map((s) => s.ends.length), ...(S.branches || []).filter((b) => b.mode === "splice").map(() => 2)];
    const list = String(S.spl.wires || "").split(/[,;\s]+/).map((s) => parseInt(s, 10)).filter((n) => n > 0).map((n) => Math.max(2, n));
    if (list.length > 1) return list;
    const cnt = Math.max(0, parseInt(S.spl.count, 10) || 0);
    return Array.from({ length: cnt }, () => list[0] || 2);
  }
  const spliceEnds_ = () => spliceSizes_().reduce((s, n) => s + n, 0);
  function freeEnds_() {
    if (topologyOn_()) return physicalConnections_().flatMap((c) => [c.from, c.to])
      .filter((at) => at.kind === "free" && !physicalOverride_(at.end) && endpointsOnSide_(at.end.side).length > 0).length;
    const wires = activeWires_();
    const qty = (w: WireEntry) => Number(w.qty) || 1;
    let ends = wires.reduce((s, w) => s + qty(w), 0) * 2;
    (["A", "B"] as Side[]).forEach((side) => {
      if (endpointsOnSide_(side).length) return;
      ends -= wires.reduce((s, w) => s + qty(w), 0);
    });
    S.endpoints.forEach((e) => {
      const set = new Set(routedWireIdxs_(e));
      // Провод ×N, разведённый по контактам нескольких разъёмов стороны (сростки «Сложной сборки»), приходит сюда не
      // всеми концами — столько, сколько здесь контактов.
      wires.forEach((w) => { if (set.has(w.idx)) ends -= wireCores_(w) > 1 ? qty(w) : Math.min(qty(w), endUnits_(e, w)); });
    });
    return Math.max(0, ends - spliceEnds_());
  }
  // Концы под сростки зачищает станок резки (владелец 16.10) — и тогда, когда у жгута есть хвосты: отдельной «Зачистки
  // концов под сростки» нет.
  const spliceStripAtCut_ = () => spliceEnds_() > 0;
  function capTube_() {
    if (!isComplex_() || !S.cap.enabled || tailTinOn_() || tailLugOn_() || !freeEnds_()) return null;
    return getCompById(S.cap.tut) || null;
  }
  // ── Хвосты: зачистка и лужение ──
  const tailTinOn_ = () => isComplex_() && !!S.tailTin?.enabled;
  /** Хвосты схемы соединений (S.tails) у проводов, что есть в форме. */
  function tailEnds_(): WireEnd[] {
    if (!isComplex_()) return [];
    const alive = new Map(activeWires_().map((w) => [w.idx, unitCount_(w)]));
    return (S.tails || []).filter((e) => (alive.get(e.idx) ?? 0) > e.unit && !physicalOverride_(e));
  }
  /** Конец стороны В без разъёмов, который зачищает (и лудит) прежнее «Лужение свободных концов» / «Зачистка свободных
   *  концов» — его хвостовая обработка второй раз не трогает. */
  function freeEndStripped_(e: WireEnd) {
    if (e.side !== "B" || endpointsOnSide_("B").length) return false;
    return S.freeStrip.enabled || freeEndTinned_(e);
  }
  function freeEndTinned_(e: WireEnd) {
    if (e.side !== "B" || endpointsOnSide_("B").length || !S.tin.enabled) return false;
    return tinWireIndices_().includes(activeWires_().findIndex((w) => w.idx === e.idx));
  }
  /** Хвост, который режет, зачищает и лудит станок (CUT_WIRE+2strip+tin, владелец 16.10): провод одной жилы, другой его
   *  конец — в сростке, лужение хвостов включено и карта есть в библиотеке. Хвост провода с разъёмом на другом конце —
   *  своими операциями, как раньше. */
  function tailAtCut_(e: WireEnd) {
    if (physicalOverride_(e)) return false;
    if (!tailTinOn_() || !hasTemplateCode_(TAIL_CUT_CODE_)) return false;
    const w = activeWires_().find((x) => x.idx === e.idx);
    return !!w && wireCores_(w) <= 1 && endJoined(S, e.idx, e.unit, e.side === "A" ? "B" : "A") === "splice";
  }
  /** Хвосты, которые зачищают и лудят свои операции (не станок резки). */
  const tailLeft_ = () => tailEnds_().filter((e) => !tailAtCut_(e));
  /** «Зачистка и лужение хвостов»: зачистка тех хвостов, что не зачистила резка (длина по умолчанию 3 мм). */
  function tailStripOp_(): OpSpec | null {
    if (!tailTinOn_()) return null;
    const ends = tailLeft_().filter((e) => !freeEndStripped_(e));
    if (!ends.length) return null;
    const len = tailStripMm(S);
    const a = ends.some((e) => e.side === "A"), b = ends.some((e) => e.side === "B");
    return { type: "stripCable", opKey: "stripTail", tmplHint: "STRIP_WIRE", cat: "Разделка", tutCount: ends.length,
      label: `Зачистка хвостов (${len.replace(".", ",")} мм) — ${ends.length} конц.`,
      strip: { a, lenA: a ? len : "", b, lenB: b ? len : "" } };
  }
  /** Хвосты, которые лудит «Зачистка и лужение хвостов» (без тех, что уже лудит «Лужение свободных концов»). */
  const tailTinEnds_ = () => (tailTinOn_() ? tailLeft_().filter((e) => !freeEndTinned_(e)) : []);
  function tailTinOp_(ends: WireEnd[]): OpSpec {
    return { type: "tin", opKey: "tinTail", cat: "Лужение", ...(hasTemplateCode_("SDR_tin") ? { tmplHint: "SDR_tin" } : {}),
      wireIdxs: [...new Set(ends.map((e) => e.idx))], units: ends.length, label: `Лужение хвостов — ${ends.length} конц.` };
  }
  // ── Хвосты: наконечники ──
  const tailLugOn_ = () => isComplex_() && !!S.tailLug?.enabled;
  // «В архив» (L15b): типы наконечников на выбор — без архивных (по артикулу архивный находится, как раньше).
  const lugRecs_ = () => (D.lugRecords || []).filter((r) => !r.archived);
  /** Типы наконечников справочника (без «ПМ» под пайку). */
  const lugTypes_ = () => lugTypes(lugRecs_());
  /** Тип наконечника хвостов: выбранный, иначе тип наконечника из состава, иначе НШВИ, иначе первый в справочнике. */
  function tailLugType_() {
    const types = lugTypes_();
    const own = (S.tailLug?.type || "").trim();
    if (own) return own;
    const inBom = comps().map((c) => lugByArt(lugRecs_(), c.art || c.name || "")).find((r) => r && lugCrimpOf(r.type));
    if (inBom) return inBom.type;
    return types.find((t) => /^ншви$/i.test(t)) || types[0] || "";
  }
  /** Ширина диапазона сечений наконечника (мм², иначе AWG): узкий подходит точнее. */
  function lugSpan_(r: LugRec) {
    const g = terRange_(r);
    if (!g) return Infinity;
    return g.mm2Min != null ? g.mm2Max! - g.mm2Min : g.awgMax! - g.awgMin!;
  }
  /** Сечение провода под наконечник: AWG или мм² по базе монтажных проводов, марки вне базы — дробное число наименования
   *  («НВ4 0,2 красный» → 0,2 мм², как сечение читает сервер), кабель «4x0,35» числом не считается. */
  function lugGauge_(c: Comp | null) {
    const g = wireGaugeOf_(c);
    if (g.awg != null || g.mm2 != null || !c) return g;
    const s = `${c.art || ""} ${c.name || ""}`;
    if (/\d\s*[xх×*]\s*\d/i.test(s)) return g;
    const m = /(?:^|\s)(\d+[.,]\d+)(?=\s|$)/.exec(s);
    return m ? { awg: null, mm2: Number(m[1].replace(",", ".")) } : g;
  }
  /** Наконечники справочника под провод: диапазон сечений записан и провод в него входит. */
  function lugsFor_(c: Comp | null, type?: string) {
    const g = lugGauge_(c);
    if (g.awg == null && g.mm2 == null) return [];
    return lugRecs_().filter((r) => {
      if ((type && r.type !== type) || !lugCrimpOf(r.type)) return false;
      const fit = wireFitsTerminal_(g, terRange_(r));
      return fit.basis !== "" && fit.ok;
    });
  }
  /** Подбор наконечника по сечению (владелец 29.10): из наконечников типа под сечение провода — тот, что есть в составе,
   *  иначе с самым узким диапазоном сечений, при равных — первый по артикулу. */
  function autoLug_(c: Comp | null, type: string): LugRec | null {
    const fit = lugsFor_(c, type);
    if (!fit.length) return null;
    const inBom = (r: LugRec) => (lugComp_(r) ? 1 : 0);
    return fit.slice().sort((a, b) => inBom(b) - inBom(a) || lugSpan_(a) - lugSpan_(b)
      || lugArt(a).localeCompare(lugArt(b), "ru", { numeric: true }))[0];
  }
  /** Наконечник в составе: строка состава с его артикулом (её наименование — в комплектующие ЭТК). */
  const lugComp_ = (lug: LugRec) => comps().find((c) => !!lugByArt([lug], c.art || c.name || "")) || null;
  /** Наконечники хвостов по проводам: провод, его концы-хвосты, сечение, наконечник (выбранный или по сечению), длина
   *  зачистки (из записи наконечника, иначе «Зачистка хвоста») и припуски. `problem` — почему наконечника нет. `strip` — число полуавтомату (cutterStrip_),
   *  `stripBase` — как длину пишет база (`byHand` — её и печатает операция: выбрана ручная карта), `stripRow` — чья она (lugStrip_); `open` — почему её не взять: сборки нет, пока не поправят строки. */
  function tailLugPlan_(): Array<{ idx: number; comp: Comp | null; ends: WireEnd[]; section: string; lug: LugRec | null; auto: boolean;
    options: LugRec[]; others: LugRec[]; strip: string; stripBase: string; byHand: boolean; stripRow: LugRec | null; stripFromDb: boolean; open: string; problem: string }> {
    if (!tailLugOn_()) return [];
    const type = tailLugType_();
    const byWire = new Map<number, WireEnd[]>();
    tailEnds_().forEach((e) => byWire.set(e.idx, [...(byWire.get(e.idx) || []), e]));
    return activeWires_().filter((w) => byWire.has(w.idx)).map((w) => {
      const comp = getCompById(w.compId);
      const g = lugGauge_(comp);
      const section = g.awg != null ? `${g.awg} AWG` : g.mm2 != null ? `${String(g.mm2).replace(".", ",")} мм²` : "";
      const art = (S.tailLug?.arts?.[String(w.idx)] || "").trim();
      const chosen = art ? lugByArt(lugRecs_(), art) : null;
      const lug = art ? chosen : autoLug_(comp, type);
      const options = lugsFor_(comp);
      // Свой выбор — любой наконечник справочника: под сечение провода — первыми, остальные — отдельной группой.
      const others = lugRecs_().filter((r) => !!lugCrimpOf(r.type) && !options.includes(r));
      const { row: stripRow, open } = lugStrip_(lugRecs_(), lug, w), stripBase = (stripRow?.strip || "").trim(), own = cutterStrip_(stripBase);
      const problem = lug ? "" : art ? `нет в справочнике: ${art}` : !section ? "сечение провода не определено" : "нет наконечника под сечение";
      return { idx: w.idx, comp, ends: byWire.get(w.idx)!, section, lug, auto: !art, options, others, strip: open ? "" : own || tailStripMm(S), stripBase, byHand: !!lug && !stripsByMachine_(lugStripCard_(lugCrimpOf(lug.type) || "lug")), stripRow,
        stripFromDb: !!own, open, problem };
    });
  }
  /** Строка справочника, чью длину зачистки берёт наконечник `lug` на этом проводе: обычно она одна; несколько — на разные сечения (rowsFor_). Подходят проводу
   *  несколько, и длины в них разные, — `open`: почему не взята ни одна. */
  function lugStrip_(lugs: ReadonlyArray<LugRec>, lug: LugRec | null, w: WireEntry): { row: LugRec | null; open: string } {
    const all = lug ? sameArticle_(lugs, lug, lugArt(lug)) : [], rows = rowsFor_(all, [w]);
    return lug && oneStrip_(rows, true) === null ? { row: null, open: rowsApart_(lugArt(lug), all, [w]) } : { row: rows.find((row) => row === lug) ?? rows[0] ?? null, open: "" };
  }
  /** Наконечник на хвосте провода wIdx стороны side — для припусков L+/L− (как терминал разъёма). */
  function tailLugAt_(wIdx: number, side: Side): LugRec | null {
    const row = tailLugPlan_().find((r) => r.idx === wIdx);
    return row && row.lug && row.ends.some((e) => e.side === side) ? row.lug : null;
  }
  /** Опрессовка наконечника → зачистки на его длину (строк наконечника на разные сечения бывает несколько — тогда и длин): раньше них он не обжимается, в каком бы порядке
   *  технолог ни сохранил операции (applyOpOrder). */
  const lugStrips_ = new Map<string, readonly string[]>();
  /** Порядок операций, в котором наконечник обжимали бы до зачистки на его длину, — генератор его не примет. */
  const lugTooEarly_ = (order: readonly string[]) => [...lugStrips_].some(([crimp, strips]) => order.includes(crimp) && strips.some((key) => order.indexOf(key) > order.indexOf(crimp)));
  /** Зачистка под наконечники вида `kind`: первая (`stripLugF`) или, когда длин несколько, следующая (`stripLugF2`) — карту она берёт у первой, пока своей нет. */
  const lugStripCard_ = (kind: LugCrimp, i = 0) => {
    const key = `stripLug${{ ferrule: "F", lug: "L", tube: "T" }[kind]}`;
    return { type: "stripCable", opKey: i ? `${key}${i + 1}` : key, tmplHint: STRIP_WIRE_CODE_, cat: "Разделка", ...(i ? { tmplFrom: key } : {}) };
  };
  /** Операции наконечников хвостов (владелец 29.10): по виду — втулочные (НШВ, НШВИ), кабельные (НКИ, НВИ, РПИ…), трубчатые —
   *  своя зачистка (отдельно от резки, длина из справочника) и своя опрессовка на каждый артикул (свои нормы и аппликатор).
   *  У полуавтомата зачистки одна настройка длины: наконечникам с разной длиной — своя операция на каждую, от меньшей к большей. Ключ первой — прежний общий
   *  (`stripLugF`), дальше `stripLugF2`, `stripLugF3`: карту и введённое время они берут у первой, пока своих нет.
   *  Выбрана ручная карта — концы зачищает человек: операция одна и печатает длины, как их пишет справочник («5–6 / 7–8»). */
  function tailLugOps_(): OpSpec[] {
    const rows = tailLugPlan_().filter((r) => r.lug);
    const kindOf = (r: (typeof rows)[number]) => lugCrimpOf(r.lug!.type) || "lug";
    const kinds: LugCrimp[] = [];
    rows.forEach((r) => { if (!kinds.includes(kindOf(r))) kinds.push(kindOf(r)); });
    const ops: OpSpec[] = [];
    const tag: Record<LugCrimp, string> = { ferrule: "F", lug: "L", tube: "T" };
    const mm = (v: string) => v.replace(".", ",");
    kinds.forEach((kind) => {
      const own = rows.filter((r) => kindOf(r) === kind);
      const uniq = (list: string[], by: string) => [...new Set(list)].join(by);
      const count = (list: typeof own) => list.reduce((sum, r) => sum + r.ends.length, 0), has = (list: typeof own, side: Side) => list.some((r) => r.ends.some((e) => e.side === side));
      const title = (what: string, mms: string, n: number) => `Зачистка под наконечники ${what} (${mms} мм) — ${n} конц.`;
      const was = { label: title(uniq(own.map((r) => r.lug!.type), ", "), uniq(own.map((r) => mm(r.stripBase || r.strip)), " / "), count(own)), tutCount: count(own) };
      const byHand = !stripsByMachine_(lugStripCard_(kind)), asBase = (list: typeof own) => uniq(list.map((r) => mm(r.open ? "" : r.stripBase || r.strip)), " / ");
      const size = (r: (typeof rows)[number]) => (byHand ? 0 : Number(r.strip.replace(",", "."))), sizes = [...new Set(own.map(size))].sort((x, y) => x - y);
      const stripKey = (i: number) => lugStripCard_(kind, i).opKey, artOf = (r: (typeof rows)[number]) => lugArt(r.lug!);
      // Один наконечник на разных длинах — строки справочника на разные сечения: по артикулу концы не различить, говорит сечение.
      const named = (r: (typeof rows)[number]) => (r.stripRow && own.some((x) => artOf(x) === artOf(r) && size(x) !== size(r)) ? `${artOf(r)} (${rowSizes(r.stripRow)})` : artOf(r));
      sizes.forEach((length, i) => {
        const mine = own.filter((r) => Object.is(size(r), length)), n = count(mine), a = has(mine, "A"), b = has(mine, "B"), card = lugStripCard_(kind, i), hand = !stripsByMachine_(card);
        const len = hand ? asBase(mine) : mm(mine[0].strip), at = (side: Side) => (hand ? asBase(mine.filter((r) => r.ends.some((e) => e.side === side))) : len);
        // Операций одного вида несколько — у каждой артикулы её наконечников: какие концы на какую длину, одним числом не сказать.
        const arts = sizes.length > 1 ? [...new Set(mine.map(named))] : [];
        const label = title(arts.length ? arts.join(", ") : uniq(mine.map((r) => r.lug!.type), ", "), len || "?", n);
        ops.push({ ...card, tutCount: n, label,
          strip: { a, lenA: a ? at("A") : "", b, lenB: b ? at("B") : "" }, ...(arts.length ? { lugArts: arts } : {}), ...(!i && was.label !== label ? { was } : {}) });
      });
      const lugs: LugRec[] = [];
      own.forEach((r) => { if (!lugs.includes(r.lug!)) lugs.push(r.lug!); });
      const card = lugCardCode_(kind);
      lugs.forEach((lug, i) => {
        const mine = own.filter((r) => r.lug === lug);
        const n = mine.reduce((sum, r) => sum + r.ends.length, 0);
        const sides = new Set(mine.flatMap((r) => r.ends.map((e) => e.side)));
        const opKey = `prsLug${tag[kind]}${i + 1}`;
        lugStrips_.set(opKey, sizes.flatMap((length, at) => (mine.some((r) => Object.is(size(r), length)) ? [stripKey(at)] : [])));
        ops.push({ type: "prsTerm", opKey, side: sides.has("A") ? "A" : "B",
          label: `Опрессовка ${LUG_CRIMP_NAMES[kind]} ${lugArt(lug)} — ${n} шт`, cat: "Опрессовка наконечников",
          ...(card ? { tmplHint: card } : {}), termArt: lugArt(lug),
          ...(topologyOn_() ? { physicalEnds: mine.flatMap((r) => r.ends) } : {}),
          lugEnds: mine.map((r) => ({ idx: r.idx, units: r.ends.length })) });
      });
    });
    return ops;
  }
  // ── Способ сростка и гильзы ──
  const splMethod_ = (): SpliceMethod => S.spl.method || "solder";
  /** Гильзы состава для сростков: строки «Др»/«Терминал» с «гильз», «НШВ», «ГС 2,5» (КВТ ГС) или «sleeve» в названии. */
  function spliceSleeveComps_() {
    // «НШВИ»/«НКИ»/«РПИ»… — наконечники свободных концов: гильзой сростка они становятся, только когда сростки есть.
    const hasSplices = spliceSizes_().length > 0;
    return comps().filter((c) => /^\s*(?:др|терминал)/i.test(c.type || "") && /гильз|ншв|sleeve|(?:^|[^а-яёa-z])гс[\s-]*\d/i.test(`${c.name || ""} ${c.art || ""}`)
      && (hasSplices || !isLugComp_(c)));
  }
  /** Места выбора гильзы: сростки схемы С1…Сn по одному; сростки без точки на схеме (числом, ответвления) — одним местом. */
  function spliceSlots_(): Array<{ key: string; label: string; count: number; wires: number }> {
    const sizes = spliceSizes_();
    if (!sizes.length) return [];
    const all = S.splices || [];
    const drawn = all.filter((s) => s.ends.length >= 2).slice(0, sizes.length);
    const slots = drawn.map((s) => ({ key: s.id, label: spliceName(S, s), count: 1, wires: s.ends.length }));
    const rest = sizes.length - drawn.length;
    if (rest > 0) slots.push({ key: SPLICE_REST_, label: drawn.length ? "остальные" : "все сростки", count: rest, wires: 0 });
    return slots;
  }
  /** Сростки схемы по строкам для формы: «С1», сколько проводов и откуда каждый (разъём и контакт противоположного конца
   *  провода; конец, ушедший в другой сросток или хвост, — «к С2» / «к хвосту»). Пусто — на схеме сростков нет. */
  function spliceRows_(withLone = false): Array<{ id: string; label: string; size: number; wires: Array<{ art: string; from: string; end: WireEnd }> }> {
    const all = S.splices || [];
    return all.filter((sp) => withLone || sp.ends.length >= 2).map((sp) => ({
      id: sp.id, label: spliceName(S, sp), size: sp.ends.length,
      wires: sp.ends.map((e) => {
        const w = activeWires_().find((x) => x.idx === e.idx);
        const c = w ? getCompById(w.compId) : null;
        const art = c ? c.art || c.name || "" : "";
        const other: Side = e.side === "A" ? "B" : "A";
        if (!w) return { art, from: "", end: e };
        const ep = unitEndpoint_(w, e.unit, other);
        if (ep) {
          const pin = corePinsOf_(ep, e.idx)[e.unit];
          return { art, from: `${(ep.label || "").trim() || endName_(ep)}${pin != null ? ` конт. ${pin}` : ""}`, end: e };
        }
        const next = all.find((x) => x !== sp && x.ends.some((y) => y.idx === e.idx && y.unit === e.unit && y.side === other));
        if (next) return { art, from: `к ${spliceName(S, next)}`, end: e };
        return { art, from: endJoined(S, e.idx, e.unit, other) === "tail" ? "к хвосту" : "", end: e };
      }),
    }));
  }
  /** Гильза места: выбор технолога (и «— нет —»), иначе единственная гильза состава. */
  function spliceSleeveOf_(key: string): Comp | null {
    const picked = S.spl.sleeves?.[key];
    if (picked !== undefined) return getCompById(picked);
    const list = spliceSleeveComps_();
    return list.length === 1 ? list[0] : null;
  }
  /** Гильзы сростков (ленточный обжим — его материал): строка состава и число сростков на неё; места без гильзы — missing. */
  function spliceSleeves_(): { items: Array<{ comp: Comp; count: number }>; missing: string[] } {
    const items: Array<{ comp: Comp; count: number }> = [], missing: string[] = [];
    const method = splMethod_();
    if (method === "solder" || method === "ultrasonic") return { items, missing };
    const add = (comp: Comp, count: number) => { const same = items.find((x) => x.comp === comp); if (same) same.count += count; else items.push({ comp, count }); };
    const slots = spliceSlots_();
    if (method === "band") {
      const comp = getCompById(S.spl.band), total = slots.reduce((n, s) => n + s.count, 0);
      if (comp && total) add(comp, total);
      return { items, missing };
    }
    slots.forEach((slot) => { const comp = spliceSleeveOf_(slot.key); if (comp) add(comp, slot.count); else missing.push(slot.label); });
    return { items, missing };
  }
  function foldOps_(): OpSpec[] {
    if (!isComplex_()) return [];
    let n = 0;
    S.endpoints.forEach((e) => {
      if (e.method !== "crimp" || !e.fold) return;
      const set = new Set(routedWireIdxs_(e));
      activeWires_().forEach((w) => { if (set.has(w.idx)) n += endUnits_(e, w); });
    });
    if (S.spl.fold && splMethod_() === "sleeve") n += spliceEnds_();
    return n ? [{ type: "foldCore", opKey: "foldCore", tmplHint: "PREP_FOLD", cat: "Подготовка", tutCount: n,
      label: `Складывание жилы — ${n} конц.` }] : [];
  }
  function capOps_(): OpSpec[] {
    const tube = capTube_();
    if (!tube) return [];
    const n = freeEnds_();
    const norm = qtyNum(tube);
    const len = (S.cap.len || "").trim() || (norm > 0 ? String(Math.round(norm * 1000 / n)) : "");
    return [
      { type: "cutTut", opKey: "cutCap", tmplHint: "CUT_TUT_short", cat: "Резка",
        label: `Резка ${tube.art || tube.name} на свободные концы — ${n}×${len || "?"} мм`,
        tutArt: tube.art || tube.name || "", tutName: tube.name || tube.art || "", tutCount: n, tutSegs: [{ len, count: n }] },
      { type: "endCap", opKey: "endCap", tmplHint: "INS_END_CAP", cat: "Монтаж", tutCount: n,
        shrinkMaterials: tubeMaterials_([tube]),
        label: `Заделка свободных концов — ${n} шт` },
    ];
  }
  function sealOp_(): OpSpec | null {
    if (!isComplex_() || !S.seal.enabled) return null;
    const c = getCompById(S.seal.mat);
    if (!c) return null;
    // Правила G3: компаунд не герметик — его льёт «Заливка компаундом» (pot), не SEAL.
    if (groupRules_() && isCompound_(c)) return null;
    const places = Math.max(1, parseInt(S.seal.places, 10) || 1);
    return { type: "seal", opKey: "seal", tmplHint: "SEAL", cat: "Герметизация",
      label: `Герметизация — ${c.art || c.name}, мест: ${places}`,
      sealArt: c.art || c.name || "", sealName: c.name || c.art || "", sealQty: String(c.qty || ""), sealPlaces: places };
  }
  function spliceWelded_() {
    if (splMethod_() === "ultrasonic") return true;
    if (splMethod_() !== "solder") return false;
    const id = templateIdFor({ type: "splice", opKey: "splice", tmplHint: SPLICE_TMPL.solder, cat: "Пайка", label: "" });
    const t = (D.templates || []).find((x) => x.id === id);
    return !!(t && /US_WELD|сварк/i.test(t.title || ""));
  }
  /** Трубка сростков (длина и позиция состава) или null — трубки на сростки нет. */
  function spliceTube_(): { comp: Comp; len: string } | null {
    const len = (S.spl.tut || "").trim();
    const tut = getCompById(S.spl.tutMat) || bomTut_();
    return len && tut ? { comp: tut, len } : null;
  }
  /** Гильзы группы сростков (ПФ «Опрессовка С1, С2»): сростки схемы `ids` и сростки без точки на схеме (`rest`). */
  function groupSleeves_(ids: string[], rest: number): Array<{ comp: Comp; count: number }> {
    const items: Array<{ comp: Comp; count: number }> = [];
    const add = (comp: Comp | null, count: number) => {
      if (!comp || !count) return;
      const same = items.find((x) => x.comp === comp);
      if (same) same.count += count; else items.push({ comp, count });
    };
    const method = splMethod_();
    if (method === "band") add(getCompById(S.spl.band), ids.length + rest);
    else if (method === "sleeve") {
      ids.forEach((id) => add(spliceSleeveOf_(id), 1));
      add(spliceSleeveOf_(SPLICE_REST_), rest);
    }
    return items;
  }
  /** Операции одной группы сростков (владелец 17.10, окончательно): пайка / опрессовка / сварка → надеть трубку на готовый
   *  сросток → усадка. `names` — «С1, С2» (пусто — сростки без точки на схеме), `n` — номер группы в ключах операций (0 —
   *  группа одна). Зачищает концы станок резки. */
  const explicitSpliceTube_ = (id: string) => topologyOn_() && (S.topology?.tubes || []).some((t) => t.target.kind === "splice" && t.target.spliceId === id);
  function spliceGroupOps_(sizes: number[], names: string, n: number, sleeves: Array<{ comp: Comp; count: number }>, spliceIds: string[] = []): OpSpec[] {
    const cnt = sizes.length;
    if (!cnt) return [];
    const suffix = n ? String(n) : "";
    const wires = sizes.every((x) => x === sizes[0]) ? String(sizes[0]) : sizes.join(", ");
    const tube = spliceTube_();
    const where = names ? ` ${names}` : "";
    const ops: OpSpec[] = [];
    // Пайка — как до 16.10 (название и карта те же); опрессовка гильзой и ленточный обжим — со способом и гильзами.
    const method = splMethod_();
    const how = { sleeve: " опрессовкой гильзой", band: " ленточным обжимом", ultrasonic: " ультразвуковой сваркой", solder: "" }[method];
    const used = sleeves.map((x) => `${x.comp.art || x.comp.name} ×${x.count}`);
    // Карты УЗ сварки (US_WELD) в библиотеке может не быть — подсказка остаётся, в названии видно, что карточку надо уточнить.
    const noCard = method === "ultrasonic" && !hasTemplateCode_(SPLICE_TMPL.ultrasonic) ? " (карточка — уточнить)" : "";
    ops.push({ type: "splice", opKey: "splice" + suffix, tmplHint: SPLICE_TMPL[method],
      ...(topologyOn_() ? { spliceIds } : {}),
      cat: method === "solder" ? "Пайка" : method === "ultrasonic" ? "УЗ сварка" : "Опрессовка", units: cnt,
      sleeveItems: sleeves.map((x) => ({ art: x.comp.art || x.comp.name || "", name: x.comp.name || x.comp.art || "", count: x.count })),
      label: `Сростки${where}${how} — ${cnt} шт по ${wires} провода${used.length ? `: ${used.join(", ")}` : ""}${noCard}` });
    const tubeCount = cnt - spliceIds.filter(explicitSpliceTube_).length;
    const legacyIds = spliceIds.filter((id) => !explicitSpliceTube_(id));
    const tubeWhere = topologyOn_() && tubeCount !== cnt ? ` ${legacyIds.map((id) => {
      const sp = (S.splices || []).find((s) => s.id === id)!;
      return spliceName(S, sp);
    }).join(", ") || "остальные"}` : where;
    if (tube && tubeCount > 0) {
      ops.push({ type: "insTut", opKey: "insSpl" + suffix, tmplHint: "INS_TUT", cat: "Монтаж", tutCount: tubeCount,
        ...(topologyOn_() ? { spliceIds: legacyIds } : {}),
        label: `Надеть трубку на ${tubeCount > 1 ? "сростки" : "сросток"}${tubeWhere} — ${tubeCount} шт` });
      ops.push({ type: "heatTut", opKey: "heatSpl" + suffix, tmplHint: "HEAT_TTK_short", cat: "Усадка", tutCount: tubeCount,
        ...(topologyOn_() ? { spliceIds: legacyIds } : {}),
        label: `Усадка трубки на сростках${tubeWhere} — ${tubeCount} шт` });
    }
    return ops;
  }

  // ── Резка на станках ──
  function terHasAutoApplicator_(art: string) {
    const r = findTerRecord_(art);
    return !!(r && String(r.applicator || "").split(/[/,;]/).some((s) => /^[AА]\d+$/i.test(s.trim())));
  }
  /** Можно ли обжать концы разъёма на автомате резки: "" — можно; "applicator" — у терминала в БД.ТЕР нет автоматического
   *  аппликатора (A…); "other" — пайка, нет терминала, групповой обжим, складывание, RJ, наконечник, кабель в оболочке. */
  function crimpCutEpBlock_(e: Endpoint): "" | "applicator" | "other" {
    // A preload must remain possible before either physical end is closed; use separate crimp operations.
    if (topologyOn_()) return "other";
    if (e.method !== "crimp" || !e.termId || e.double || epDoublePins_(e).length > 0 || (e.fold && isComplex_()) || isRjEndpoint_(e)) return "other";
    const t = getCompById(e.termId);
    if (!t || LUG_RE_.test(t.art || t.name || "")) return "other";
    const routed = new Set(routedWireIdxs_(e));
    if (activeWires_().some((w) => routed.has(w.idx) && jacketedAt_(e, w))) return "other";
    return terHasAutoApplicator_(t.art || t.name) ? "" : "applicator";
  }
  /** Можно ли обжать сторону на автомате резки: "" — да (партиями по терминалам, владелец 16.10: разные терминалы стороны
   *  обжимаются каждый своей партией, терминал без аппликатора автомата — вручную); "applicator" — ни у одного терминала
   *  стороны нет аппликатора автомата; "other" — пайка, групповой обжим, складывание, RJ, наконечник, кабель, нет проводов. */
  function crimpCutBlock_(side: Side): "" | "applicator" | "other" {
    const eps = endpointsOnSide_(side);
    if (!eps.length || !eps.some((e) => routedWireIdxs_(e).length > 0)) return "other";
    const blocks = eps.map(crimpCutEpBlock_);
    if (blocks.includes("other")) return "other";
    return blocks.includes("") ? "" : "applicator";
  }
  function crimpCutSides_(): Side[] {
    return (["A", "B"] as Side[]).filter((side) => !crimpCutBlock_(side));
  }
  /** Разъём, концы которого станок обжимает при резке: его сторона обжимается на автомате и у терминала есть аппликатор. */
  const epCrimpAtCut_ = (e: Endpoint | null | undefined) => !!e && crimpCutActiveSides_().includes(e.side) && crimpCutEpBlock_(e) === "";
  /** Разъём, где стоит конец жилы `k` провода на стороне: по распиновке; контакта нет — единственный разъём стороны, куда
   *  заведён провод (или первый, пока распиновки у провода нет нигде). Конец в сростке или хвосте («Сложная сборка») — null. */
  function unitEndpoint_(w: WireEntry, k: number, side: Side): Endpoint | null {
    if (topologyOn_()) {
      const at = physicalAt_({ idx: w.idx, unit: k, side });
      return at.kind === "pin" ? epById_(at.epId) : null;
    }
    if (isComplex_() && endJoined(S, w.idx, k, side)) return null;
    const eps = endpointsOnSide_(side).filter((e) => routedWireIdxs_(e).includes(w.idx));
    const pinned = eps.find((e) => corePinsOf_(e, w.idx)[k] != null);
    if (pinned) return pinned;
    return eps.length === 1 || !eps.some((e) => corePinsOf_(e, w.idx).some((p) => p != null)) ? eps[0] || null : null;
  }
  /** Почему сторону с обжимом нельзя обжать на автомате резки: короткая строка для формы («сторона В: есть пайка —
   *  обжим вручную», «сторона В: у 2 проводов не выбран терминал») или "" — можно либо на стороне нечего обжимать. */
  function crimpCutSideNote_(side: Side): string {
    const eps = endpointsOnSide_(side);
    if (!eps.some((e) => e.method === "crimp") || !crimpCutBlock_(side)) return "";
    const tail = " — обжим вручную";
    const head = `сторона ${endRu_(side)}: `;
    const wiresOf = (list: Endpoint[]) => {
      const routed = new Set(list.flatMap(routedWireIdxs_));
      return activeWires_().filter((w) => routed.has(w.idx)).reduce((n, w) => n + (Number(w.qty) || 1), 0);
    };
    const bare = eps.filter((e) => e.method === "crimp" && !e.termId);
    if (bare.length) {
      const n = wiresOf(bare);
      // Без терминала опрессовки нет вовсе (ни на станке, ни вручную) — только напоминание выбрать терминал.
      return `${head}у ${n} ${n % 10 === 1 && n % 100 !== 11 ? "провода" : "проводов"} не выбран терминал`;
    }
    if (eps.some((e) => e.method !== "crimp")) return `${head}есть пайка${tail}`;
    if (crimpCutBlock_(side) === "applicator") {
      const arts = [...new Set(eps.map((e) => { const t = getCompById(e.termId); return t ? t.art || t.name : ""; }).filter(Boolean))];
      return `${head}у ${arts.join(", ") || "терминала"} нет аппликатора автомата (A…)${tail}`;
    }
    return `${head}двойной обжим, сложенная жила, RJ, наконечник или кабель${tail}`;
  }
  /** Партии обжима при резке для формы (владелец 16.10): «А — SYM-001T-P0.6: 4 пр., SHF-001T-0.8BS: 2 пр.; В —
   *  T-DS1071-SC600: 4 пр.; А и В — SYM-001T-P0.6 / T-DS1071-SC600: 3 пр.», терминалы активной стороны без аппликатора
   *  автомата — «вручную: …»; концы в сростках и хвостах станок не обжимает. "" — обжима при резке нет. */
  function crimpCutBatchNote_(): string {
    const lines = crimpCutBatchLines_();
    return lines.length ? `Партии: ${lines.join("; ")}` : "";
  }
  /** Те же партии построчно для формы: «А — SYM-001T-P0.6: 4 пр., SHF-001T-0.8BS: 2 пр.», «В — …», «А и В — …», «вручную,
   *  нет аппликатора автомата: …», «концы в сростках и хвостах не обжимаются». */
  function crimpCutBatchLines_(): string[] {
    const cuts = getActiveOps().filter((o) => o.type === "cutWireCrimp");
    if (!cuts.length) return [];
    const ends = (o: OpSpec) => activeWires_().filter((w) => (o.wireIdxs || []).includes(w.idx))
      .reduce((n, w) => n + (o.wireUnits?.[w.idx] ?? unitCount_(w)), 0);
    // Группы — по ключу стороны ("A", "B", "AB"), буква — только в тексте (правила 7: «Б»).
    const where = (o: OpSpec) => (o.crimpEpIdB ? "AB" : o.side === "B" ? "B" : "A");
    const groups: string[] = [];
    ["A", "B", "AB"].forEach((key) => {
      const list = cuts.filter((o) => where(o) === key).map((o) => `${o.crimpTerms || "?"}: ${ends(o)} пр.`);
      if (list.length) groups.push(`${key === "AB" ? bothRu_() : endRu_(key)} — ${list.join(", ")}`);
    });
    const manual = crimpCutActiveSides_().flatMap((side) => endpointsOnSide_(side).filter((e) => crimpCutEpBlock_(e) === "applicator")
      .map((e) => { const t = getCompById(e.termId); return `${t ? t.art || t.name : "?"} (${endRu_(side)})`; }));
    const joined = isComplex_() && ((S.splices || []).length || (S.tails || []).length);
    return [...groups, ...(manual.length ? [`вручную, нет аппликатора автомата: ${[...new Set(manual)].join(", ")}`] : []),
      ...(joined ? ["концы в сростках и хвостах не обжимаются"] : [])];
  }
  const hasTemplateCode_ = (code: string) =>
    (D.templates || []).some((t) => String(t.title || "").split("|")[0].trim().toLowerCase() === code.toLowerCase());
  /** Есть и карта операции, и строка БД.ОП с её временами: без строки карта дала бы операцию без норм. */
  const hasOperation_ = (code: string) =>
    hasTemplateCode_(code) && (D.ops || []).some((op) => (op.opNumber || "").trim().toLowerCase() === code.toLowerCase());
  /** Провода (idx), которые станок резки обжимает на стороне `side` и тут же лудит свободным концом (CUT_WIRE+1crimp+tin):
   *  стороны В нет, блок «Лужение» включён, провод лудится и заведён в разъёмы стороны. Без карты операции в библиотеке —
   *  пусто: лужение остаётся отдельной операцией. */
  function crimpTinWireIdxs_(side: Side | "" | null): Set<number> {
    if (!side || endpointsOnSide_("B").length || !S.tin.enabled) return new Set();
    if (!hasTemplateCode_(CRIMP_TIN_CODE_)) return new Set();
    const active = activeWires_();
    const tinned = new Set(tinWireIndices_().map((i) => active[i].idx));
    return new Set(endpointsOnSide_(side).flatMap(routedWireIdxs_).filter((i) => tinned.has(i)));
  }
  const crimpCutTin_ = () => { const s = crimpCutSideSelected_(); return s !== CRIMP_BOTH_ && crimpTinWireIdxs_(s).size > 0; };
  const crimpCutMinWires_ = () => (crimpCutTin_() ? CRIMP_TIN_CUT_MIN_WIRES_ : CRIMP_CUT_MIN_WIRES_);
  /** Терминал стороны А, из-за которого резка с обжимом и лужением недоступна (нет автоматического аппликатора), или "". */
  function crimpTinNoApplicator_() {
    if (endpointsOnSide_("B").length || !S.tin.enabled || !tinWireIndices_().length || crimpCutBlock_("A") !== "applicator") return "";
    const t = getCompById(endpointsOnSide_("A")[0].termId);
    return t ? t.art || t.name || "" : "";
  }
  /** Число изделий партии, как задано (форма «Кол-во» или `D.partQty`); не задано — 0 (в отличие от partQtyFromInfo_, где «не задано» = 1). */
  function partQtyGiven_() {
    const e = Object.entries(D.assemblyInfo || {}).find(([k]) => /кол[- ]?во|количеств/i.test(k));
    return parseDecimal_(e ? String(e[1] ?? "") : "") || Number(D.partQty) || 0;
  }
  function partQtyFromInfo_() {
    return partQtyGiven_() || 1;
  }
  const batchWires_ = () => activeWires_().reduce((s, w) => s + (Number(w.qty) || 1), 0) * partQtyFromInfo_();
  function crimpCutEnabled_() {
    return S.crimpCutManual ? S.crimpCut : batchWires_() > crimpCutMinWires_();
  }
  /** Выбранная сторона обжима при резке: "A" / "B", "AB" — обе (станок с двумя аппликаторами; только когда обе стороны
   *  можно обжать на автомате), "" — обжимать нечего. Без выбора — обе стороны, если автомат может обжать обе
   *  (владелец 10.10.2026: два контакта по спецификации — обжим с двух сторон), иначе единственная доступная. */
  function crimpCutSideSelected_(): Side | typeof CRIMP_BOTH_ | "" {
    const sides = crimpCutSides_();
    if ((S.crimpCutSide === CRIMP_BOTH_ || !S.crimpCutSide) && sides.length === 2) return CRIMP_BOTH_;
    return (sides.includes(S.crimpCutSide as Side) ? S.crimpCutSide : sides[0] || "") as Side | "";
  }
  /** Стороны, которые обжимает автомат резки в этой схеме: [], [A], [B] или [A, B]. */
  function crimpCutActiveSides_(): Side[] {
    if (S.tab === "coax" || !crimpCutEnabled_()) return [];
    const s = crimpCutSideSelected_();
    if (s === CRIMP_BOTH_) return ["A", "B"];
    return s && crimpCutSides_().includes(s) ? [s] : [];
  }
  /** Трубка строки «Термоусадки на жгут»: строка состава или трубка БД.МАТ, которой в составе нет. */
  function hsComp_(id: string): Comp | null {
    const own = getCompById(id);
    if (own || !id.startsWith(REF_TUBE_)) return own;
    const name = id.slice(REF_TUBE_.length);
    const mat = (D.markMats || []).find((m) => m.name === name);
    const type = mat?.group || (/ттк/i.test(name) ? "ТТК" : "ТУТ");
    return name ? { id, type, name, art: name, qty: 0 } : null;
  }
  /** Чем уже занята трубка строки (рукав поверх разъёма, сростки, заделка концов, срез оболочки): "" — ничем. */
  function hsBusyOf_(c: Comp, onConnectors = true): string {
    if (topologyOn_() && S.topology?.tubes?.some((t) => "compId" in t.material && t.material.compId === c.id)) return "уже в физической топологии";
    if (onConnectors && S.endpoints.some((e) => shrinkOf_(e)?.comp.id === c.id)) return "уже на разъёмах";
    if (spliceEnds_() && S.spl.tutMat === c.id) return "уже на сростках";
    if (capTube_()?.id === c.id) return "уже на заделке концов";
    return jacketShrinkItems_().some((x) => x.comp.id === c.id) ? "уже на срезе оболочки" : "";
  }
  /** Строка на ствол не идёт: засев, а трубка занята (и строка формы до 17.10 — со старым правилом: сростки, заделка,
   *  срез оболочки). Ответ — чем занята, для подсказки в форме; "" — строка считается. */
  function hsRowSkip_(row: HsRow): string {
    const c = hsComp_(row.compId);
    if (!c || row.auto === false) return "";
    return hsBusyOf_(c, !!row.auto);
  }
  function harnessSleeves_() {
    if (!S.hs.enabled) return [];
    return S.hs.rows.map((row) => {
      const c = hsComp_(row.compId);
      if (!c || hsRowSkip_(row)) return null;
      const len = (row.len || "").trim();
      const cnt = Math.max(0, parseInt(row.cnt, 10) || 0);
      return cnt ? { comp: c, len, cnt } : null;
    }).filter((x): x is { comp: Comp; len: string; cnt: number } => !!x);
  }
  /** «Добавить трубку»: трубки состава, которых ещё нет в строках, и трубки БД.МАТ, которых нет в составе. */
  function hsTubeOptions_() {
    const taken = new Set(S.hs.rows.map((row) => row.compId));
    const kit = shrinkCandidates_().filter((c) => !taken.has(c.id));
    const names = new Set(comps().flatMap((c) => [c.art, c.name]).filter(Boolean).map((x) => String(x).trim().toLowerCase()));
    const ref = (D.markMats || []).filter((m) => !m.archived && /^(тут|ттк)$/i.test(m.group) && !names.has(m.name.trim().toLowerCase()) && !taken.has(REF_TUBE_ + m.name));
    return { kit, ref };
  }

  // ── Длины ──
  function terminalForWireSide_(wIdx: number, side: Side) {
    const eps = endpointsOnSide_(side).filter((e) => e.method === "crimp" && e.termId);
    const ep = eps.find((e) => routedWireIdxs_(e).indexOf(wIdx) >= 0) || null;
    return ep ? getCompById(ep.termId) : null;
  }
  function getLengthAdjustment_(wIdx?: number) {
    if (topologyOn_() && wIdx != null) {
      const w = activeWires_().find((wire) => wire.idx === wIdx);
      const totals = w ? Array.from({ length: unitCount_(w) }, (_, unit) => (["A", "B"] as const).reduce((sum, side) => {
        if (S.measureMode === "cut") return sum;
        const end = { idx: wIdx, unit, side }, at = physicalAt_(end), own = physicalOverride_(end);
        const ep = at.kind === "pin" ? epById_(at.epId) : null;
        const term = ep ? getCompById(ep.termId) : null;
        const rec = own?.kind === "lug" ? own : term ? findTerRecord_(term.art) : at.kind === "lug" ? tailLugAt_(wIdx, side) : null;
        const amount = parseLengthVal_((S.measureMode === "inner" ? rec?.lPlus : rec?.lMinus) || "");
        return sum + (S.measureMode === "inner" ? amount : -amount) + (ep?.method === "solder" ? parseLengthVal_(ep.solderAllow || "") : 0);
      }, 0)) : [0];
      if (totals.some((n) => n !== totals[0])) throw new Error("Разные припуски концов в одной строке кабеля — разделите её на отдельные отрезки.");
      return { total: totals[0] || 0, noData: false, parts: [] as string[] };
    }
    const byWire = wIdx != null;
    const epA = byWire ? null : firstCrimpEndpoint_("A");
    const epB = byWire ? null : firstCrimpEndpoint_("B");
    const termA = byWire ? terminalForWireSide_(wIdx, "A") : (epA && epA.termId ? getCompById(epA.termId) : null);
    const termB = byWire ? terminalForWireSide_(wIdx, "B") : (epB && epB.termId ? getCompById(epB.termId) : null);
    // Хвост с наконечником (владелец 29.10): припуски L+/L− наконечника — как у терминала разъёма на этой стороне.
    const terA = termA ? findTerRecord_(termA.art) : byWire ? tailLugAt_(wIdx, "A") : null;
    const terB = termB ? findTerRecord_(termB.art) : byWire ? tailLugAt_(wIdx, "B") : null;
    const mode = S.measureMode;
    const hasTermSelected = !!(termA || termB);
    if (mode === "cut") return { total: 0, noData: false, parts: [] as string[] };
    // Припуск на пайку (владелец 12.10.2026): у паяльного конца — то, что ввели в разъёме; в «длине реза по КД» он уже учтён.
    const solderEp = (side: Side) => endpointsOnSide_(side).find((e) => e.method === "solder"
      && (!byWire || routedWireIdxs_(e).indexOf(wIdx as number) >= 0)) || null;
    const saA = parseLengthVal_(solderEp("A")?.solderAllow || "");
    const saB = parseLengthVal_(solderEp("B")?.solderAllow || "");
    const solderParts = [saA ? `пайка ст.А: +${saA}` : null, saB ? `пайка ст.${endRu_("B")}: +${saB}` : null];
    if (mode === "inner") {
      const lpA = terA ? parseLengthVal_(terA.lPlus) : 0;
      const lpB = terB ? parseLengthVal_(terB.lPlus) : 0;
      return { total: lpA + lpB + saA + saB, noData: hasTermSelected && !terA && !terB,
        parts: [lpA ? `L+ ст.А: ${lpA}` : null, lpB ? `L+ ст.${endRu_("B")}: ${lpB}` : null, ...solderParts].filter(Boolean) as string[] };
    }
    const lmA = terA ? parseLengthVal_(terA.lMinus) : 0;
    const lmB = terB ? parseLengthVal_(terB.lMinus) : 0;
    return { total: -(lmA + lmB) + saA + saB, noData: hasTermSelected && !terA && !terB,
      parts: [lmA ? `L− ст.А: ${lmA}` : null, lmB ? `L− ст.${endRu_("B")}: ${lmB}` : null, ...solderParts].filter(Boolean) as string[] };
  }
  /** updateCutLength_: длина реза при общей длине + подпись формулы. */
  function cutLengthInfo() {
    const adj = getLengthAdjustment_();
    const totals = activeWires_().map((w) => getLengthAdjustment_(w.idx).total);
    const mixed = totals.length > 1 && totals.some((t) => t !== totals[0]);
    const dl = S.drawingLength;
    // Длина реза на экране — с русской запятой («160,5 мм», обход 08.12).
    const ru = (n: number) => String(n).replace(".", ",");
    if (dl > 0 && adj.parts.length > 0 && adj.total !== 0) {
      const cut = Math.round((dl + adj.total) * 100) / 100;
      const sign = adj.total >= 0 ? "+" : "−";
      return { sharedLength: cut, tone: "ok" as const,
        formula: `${ru(dl)} ${sign} ${ru(Math.abs(adj.total))} мм [${adj.parts.join(", ")}]` + (mixed ? " · у проводов разные концы — каждый режется по своим" : ""),
        value: `${ru(cut)} мм` };
    }
    if (dl > 0 && adj.noData) {
      return { sharedLength: dl, tone: "warn" as const, formula: "⚠ L+/L− не найдены в БД.ТЕР — длина реза = длине по чертежу", value: `${ru(dl)} мм` };
    }
    return { sharedLength: dl, tone: "none" as const, formula: "", value: "" };
  }
  const sharedLength = () => cutLengthInfo().sharedLength;

  // ── Свивка / лужение ──
  const twistWireIndices_ = () => (S.twist.wires === null ? activeWires_().map((_, i) => i) : S.twist.wires.filter((i) => i < activeWires_().length));
  const implicitFreeB_ = (w: WireEntry, unit: number) => !physicalOverride_({ idx: w.idx, unit, side: "B" }) && physicalAt_({ idx: w.idx, unit, side: "B" }).kind === "free";
  const tinWireIndices_ = () => (S.tin.wires === null ? activeWires_().map((_, i) => i) : S.tin.wires.filter((i) => i < activeWires_().length))
    .filter((i) => !topologyOn_() || Array.from({ length: unitCount_(activeWires_()[i]) }, (_, unit) => unit).some((unit) => implicitFreeB_(activeWires_()[i], unit)));
  /** Пары и группы свивки (twistGroups.ts): позиции кабелей, в группе два и больше. */
  const getTwistPairs = () => twistGroupsOf(S.twist.pairs, activeWires_().length);
  /** Проверка строк свивки «Пары и группы» — стоп и предупреждения (twistGroups.ts). */
  const twistProblems_ = () => (S.twist.enabled && S.twist.mode === "pairs"
    ? twistGroupProblems(S.twist.pairs, activeWires_().map((w) => { const c = getCompById(w.compId); return c ? c.art || c.name : ""; }),
      activeWires_().map(unitCount_))
    : { error: "", warnings: [] as string[] });
  const getTwistSelectionCount = () => (S.twist.mode === "pairs" ? getTwistPairs().length : twistWireIndices_().length);
  function autoDetectTwistPairs() {
    const active = activeWires_();
    const normOf = (w: WireEntry) => { const c = getCompById(w.compId); return c ? (Number(c.qty) || 0) : 0; };
    const vals = active.map(normOf);
    const valid = vals.filter((v) => v > 0);
    if (!valid.length) return [] as Array<[number, number]>;
    const base = Math.min(...valid);
    const byVal: Record<string, number[]> = {};
    active.forEach((_w, i) => {
      const v = vals[i];
      if (v <= 0) return;
      const ratio = v / base;
      if (ratio - Math.round(ratio) > 0.08) (byVal[v.toFixed(4)] = byVal[v.toFixed(4)] || []).push(i);
    });
    const pairs: Array<[number, number]> = [];
    Object.keys(byVal).forEach((k) => { const g = byVal[k]; for (let i = 0; i + 1 < g.length; i += 2) pairs.push([g[i], g[i + 1]]); });
    return pairs;
  }

  // «Ø изоляции по маркам» из базы монтажных проводов (GET /api/references/wire-dia)
  function wireGostKey_(s: string, mk: { norm: string }, byGost: Record<string, WireDiaRow>) {
    const re = new RegExp(mk.norm.split("").map((ch) => ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[\\s-]*"));
    // «ПуГВ 1х0,75»: число перед «х» — жилы, не сечение
    const nums = s.replace(re, " ").replace(/\d+\s*[хx×*]\s*(?=\d)/g, " ").match(/\d+(?:\.\d+)?/g) || [];
    const keys = nums.map((n) => String(Number(n))).filter((k) => byGost[k]);
    return keys.find((k) => byGost[k][mk.norm]) || keys[0] || null;
  }
  function wireRow_(art: string) {
    const wd = D.wireDia;
    if (!wd) return null;
    const s = String(art || "").toLowerCase().replace(/,/g, ".");
    const found = findWireMark_(s, wd.marks || []);
    if (!found) return null;
    const mk = found.mk;
    let row: WireDiaRow | null = null;
    const aw = s.match(/(\d+)\s*awg/);
    if (aw && wd.byAwg) row = wd.byAwg[aw[1]] || null;
    if (!row && wd.byGost) { const k = wireGostKey_(found.s, mk, wd.byGost); row = k ? wd.byGost[k] : null; }
    return row ? { row, mk } : null;
  }
  function lookupWireDia_(art: string) { const r = wireRow_(art); return (r && r.row[r.mk.norm]) || 0; }
  /** Ø провода (по артикулу, иначе по наименованию — как свивка его берёт) и взят ли он из старой таблицы. */
  function compWireDia_(c: Comp) {
    const art = lookupWireDia_(c.art) ? c.art : c.name;
    const r = wireRow_(art);
    const dia = (r && r.row[r.mk.norm]) || 0;
    return { dia, old: !!(r && dia && r.row[OLD_FLAG_ + r.mk.norm]) };
  }
  function wireGauge_(art: string) {
    const wd = D.wireDia;
    const s = String(art || "").toLowerCase().replace(/,/g, ".");
    const aw = s.match(/(\d+)\s*awg/);
    const awg = aw ? Number(aw[1]) : null;
    let mm2: number | null = null;
    if (wd && wd.marks && wd.byGost) {
      const found = findWireMark_(s, wd.marks);
      if (found) { const k = wireGostKey_(found.s, found.mk, wd.byGost); if (k) mm2 = Number(k); }
      // Марка вне базы монтажных (ПГВА 0,50, НВМ 0,35): сечение — отдельное число из таблицы сечений, как его берут
      // нормы обжима на сервере (technology.wire_section); «4x0,35» числом не считается.
      else mm2 = s.split(/\s+/).filter((t) => /^\d+(?:\.\d+)?$/.test(t)).map((t) => String(Number(t))).filter((k) => wd.byGost[k]).map(Number)[0] ?? null;
    }
    return { awg, mm2 };
  }
  function wireGaugeOf_(c: Comp | null) {
    if (!c) return { awg: null, mm2: null };
    const a = wireGauge_(c.art);
    return a.awg != null || a.mm2 != null ? a : wireGauge_(c.name);
  }
  function terRange_(rec: TerRec | null) {
    if (!rec) return null;
    const n = (v: string) => { const x = Number(String(v || "").replace(",", ".").replace(/[^\d.]/g, "")); return isFinite(x) && x > 0 ? x : null; };
    const af = n(rec.awgFrom), at = n(rec.awgTo), mf = n(rec.mm2From), mt = n(rec.mm2To);
    const r: { awgMin?: number; awgMax?: number; mm2Min?: number; mm2Max?: number } = {};
    if (af != null && at != null) { r.awgMin = Math.min(af, at); r.awgMax = Math.max(af, at); }
    if (mf != null && mt != null) { r.mm2Min = Math.min(mf, mt); r.mm2Max = Math.max(mf, mt); }
    return r.awgMin != null || r.mm2Min != null ? r : null;
  }
  function wireFitsTerminal_(g: { awg: number | null; mm2: number | null }, r: ReturnType<typeof terRange_>) {
    if (!g || !r) return { ok: true, basis: "", range: "" };
    if (g.awg != null && r.awgMin != null) return { ok: g.awg >= r.awgMin && g.awg <= r.awgMax!, basis: "AWG " + g.awg, range: "AWG " + r.awgMin + "–" + r.awgMax };
    if (g.mm2 != null && r.mm2Min != null) return { ok: g.mm2 >= r.mm2Min && g.mm2 <= r.mm2Max!, basis: g.mm2 + " мм²", range: r.mm2Min + "–" + r.mm2Max + " мм²" };
    return { ok: true, basis: "", range: "" };
  }
  /** Сечение провода против диапазона терминала, в который обжимается его конец (владелец 16.10: провод 0,5, чей конец В
   *  уходит в сросток, не сверяется с терминалом В). Конец в сростке или хвосте — без терминала. */
  function checkTerminalFit_() {
    const warns: string[] = [];
    activeWires_().forEach((w) => {
      const c = getCompById(w.compId);
      if (!c) return;
      const g = wireGaugeOf_(c);
      (["A", "B"] as Side[]).forEach((side) => {
        const terms: string[] = [];
        for (let k = 0; k < unitCount_(w); k++) {
          const ep = unitEndpoint_(w, k, side);
          if (ep && ep.method === "crimp" && ep.termId && !terms.includes(ep.termId)) terms.push(ep.termId);
        }
        terms.forEach((id) => {
          const t = getCompById(id);
          const r = t ? terRange_(findTerRecord_(t.art)) : null;
          if (!t || !r) return;
          const fit = wireFitsTerminal_(g, r);
          if (!fit.ok) warns.push("• «" + (c.name || c.art) + "» (" + fit.basis + ") вне диапазона терминала " + (lettersAB_() ? endRu_(side) : side) + " «" + (t.name || t.art) + "» (" + fit.range + ")");
        });
      });
    });
    return warns;
  }
  function wireGeom_(art: string) {
    const r = wireRow_(art);
    if (!r) return null;
    const Dia = r.row[r.mk.norm];
    const d = r.row.__core;
    if (!(Dia > 0 && d > 0 && Dia > d)) return null;
    const hasEps = Object.prototype.hasOwnProperty.call(EPS_BY_MARK, r.mk.norm);
    return { d, D: Dia, eps: hasEps ? EPS_BY_MARK[r.mk.norm] : 2.5, epsMark: r.mk.name, epsExplicit: hasEps };
  }
  function twistIdx_() {
    let idx = S.twist.mode === "pairs" ? getTwistPairs().reduce<number[]>((a, p) => a.concat(p), []) : twistWireIndices_();
    if (!idx.length) idx = activeWires_().map((_, i) => i);
    return idx;
  }
  function twistGeom_() {
    const active = activeWires_();
    for (const i of twistIdx_()) {
      const w = active[i];
      const c = w ? getCompById(w.compId) : null;
      const g = c ? (wireGeom_(c.art) || wireGeom_(c.name)) : null;
      if (g) return g;
    }
    return null;
  }
  /** autofillTwistDia: один общий Ø свиваемых проводов → число в поле, разные → пусто. */
  function autoTwistDia() {
    const active = activeWires_();
    const dset = new Set<number>();
    twistIdx_().forEach((i) => {
      const w = active[i];
      const c = w ? getCompById(w.compId) : null;
      const d = c ? (lookupWireDia_(c.art) || lookupWireDia_(c.name)) : 0;
      if (d > 0) dset.add(d);
    });
    return dset.size === 1 ? String([...dset][0]).replace(".", ",") : "";
  }
  const twistDiaValue = () => (S.twist.diaManual || !S.twist.enabled ? S.twist.dia : autoTwistDia());
  /** Свиваемые провода, Ø которых нет в базе монтажных проводов (марка вне базы или размера нет), — по ним видна
   *  подсказка WIRE_DIA_MISSING_ вместо молчаливого 0. Ручной Ø снимает её: свивка считается по нему. */
  function twistWiresWhere_(test: (d: ReturnType<typeof compWireDia_>) => boolean) {
    if (!S.twist.enabled || (S.twist.diaManual && parseDecimal_(S.twist.dia) > 0)) return [] as string[];
    const active = activeWires_();
    const names = new Set<string>();
    twistIdx_().forEach((i) => {
      const w = active[i];
      const c = w ? getCompById(w.compId) : null;
      if (c && test(compWireDia_(c))) names.add(c.name || c.art);
    });
    return [...names];
  }
  const twistDiaMissing_ = () => twistWiresWhere_((d) => !d.dia);
  /** Свиваемые провода, Ø которых пришёл из старой таблицы (WIRE_DIA_OLD_), — пока у размера нет источника. */
  const twistDiaOld_ = () => twistWiresWhere_((d) => d.old);
  function twistZ0Warn_(g: NonNullable<ReturnType<typeof wireGeom_>>, z0: number, p: number) {
    if (!(g && z0 > 0)) return "";
    const min = twistZ0_(g.d, g.D, 2, g.eps), max = twistZ0_(g.d, g.D, 2000, g.eps);
    if (z0 < min) return "Z₀=" + Math.round(z0) + " Ω недостижимо: для этого провода минимум ≈ " + Math.round(min) + " Ω (нужен другой провод/ε_r)";
    if (z0 > max) return "Z₀=" + Math.round(z0) + " Ω недостижимо: для этого провода максимум ≈ " + Math.round(max) + " Ω";
    if (p > 0 && p < g.D * 4) return "шаг " + String(p).replace(".", ",") + " мм нереалистично мал (< 4× Ø провода) — Z₀ требует слишком плотной свивки";
    return "";
  }
  function twistNote() {
    const g = twistGeom_();
    if (!g) return { text: "", explicit: true, warn: "" };
    return {
      text: g.epsExplicit ? `ε_r = ${g.eps} (${g.epsMark})` : `⚠ ε_r = ${g.eps} по умолчанию — марки «${g.epsMark}» нет в справочнике коэффициентов`,
      explicit: g.epsExplicit,
      warn: twistZ0Warn_(g, parseDecimal_(S.twist.z0), parseDecimal_(S.twist.pitch)),
    };
  }

  // ── Вкладки ──
  function isComplexKit_() {
    const txt = (c: Comp) => `${c.type || ""} ${c.name || ""} ${c.art || ""}`;
    const qty = (c: Comp) => Number(String(c.qty).replace(",", ".")) || 1;
    const conns = bomLists().conns.filter((c) => !/корпус|housing/i.test(txt(c)) && !/^\s*(?:плата|печатная плата|pcb)(?![a-zа-я])/i.test(`${c.art || ""} ${c.name || ""}`))
      .reduce((n, c) => n + qty(c), 0);
    if (conns > 2) return true;
    if (comps().some((c) => isLugComp_(c) || /^\s*гс\s*\d/i.test(`${c.art || ""} ${c.name || ""}`) ||
      DIODE_RE_.test(txt(c)) || SEAL_RE_.test(txt(c)))) return true;
    // Выбор вкладки — по типам Терминал/Контакт: строка «Клемма» не меняет, какой вкладкой открывается состав.
    const terms = getByTypes(TERMINAL_TYPES_).reduce((n, c) => n + qty(c), 0);
    const solder = S.endpoints.some((e) => e.method === "solder");
    // Двойной обжим в контакте — один терминал на два конца.
    const ends = activeWires_().reduce((n, w) => n + (Number(w.qty) || 1) * (wireCores_(w) || 1), 0) * 2
      - S.endpoints.reduce((n, e) => n + (e.double ? 0 : epDoublePins_(e).length), 0);
    return terms > 0 && !solder && S.endpoints.length > 1 && terms !== ends;
  }
  function complexWarning() {
    const nA = endpointsOnSide_("A").length, nB = endpointsOnSide_("B").length;
    if (isComplex_() || !(nA > 1 || nB > 1 || isComplexKit_())) return "";
    return `⚠ Состав сложнее межплатной 1+1 (разъёмов на сторону: А — ${nA}, ${endRu_("B")} — ${nB}). `
      + "Разводку жил, сростки, заделку концов, наконечники и герметизацию ведёт вкладка «Сложная сборка».";
  }

  // ── КОАКС ──
  // Пробелы, дефисы, точки и подчёркивания не различают записи: «MMCX-Male RG316» из состава = «MMCX-male RG-316» в
  // БД.КОАКС (владелец 14.10: генератор писал «нет в БД.КОАКС», а запись с размерами была).
  const coaxNorm_ = (s: string) => String(s || "").toLowerCase().replace(/[\s\-–—_.]+/g, "");
  function coaxBomConnectors_() {
    const list: Array<{ art: string; name: string }> = [];
    comps().forEach((c) => {
      if (!/разъ[её]м|соед|conn/i.test(c.type || "")) return;
      const q = Math.max(1, parseInt(String(c.qty), 10) || 1);
      for (let i = 0; i < q; i++) list.push({ art: c.art || c.name || "", name: c.name || "" });
    });
    return list;
  }
  const coaxBomCableComp_ = () => comps().find((x) => /кабель|провод/i.test(x.type || "")) || null;
  const coaxBomCable_ = () => { const c = coaxBomCableComp_(); return c ? (c.art || c.name || "") : ""; };
  const coaxBomTut_ = () => comps().find((x) => /тут/i.test(x.type || "")) || null;
  /** ТУТ на концах — трубка состава, кроме прозрачной (она защищает метки). */
  const coaxEndTutComp_ = () => comps().find((x) => /тут/i.test(x.type || "") && !CLEAR_TUBE_RE.test(`${x.name || ""} ${x.art || ""}`)) || null;
  const coaxBomSleeve_ = () => comps().find((x) => /втулк/i.test(`${x.type || ""} ${x.name || ""}`)) || null;
  // ── FAKRA / HFM (708К, владелец 25.10): конец — набор деталей (контакт с вставкой и гильзой, корпус, уплотнитель, крышка) ──
  /** Концы FAKRA/HFM из состава (см. fakraEndsFromBom_); null — обычный коакс. */
  const coaxFakra_ = (): FakraEnds => fakraEndsFromBom_(comps()
    .filter((c) => /разъ[её]м|соед|conn/i.test(c.type || ""))
    .map((c) => ({ art: c.art || c.name || "", name: c.name || "", qty: c.qty })));
  const isFakra_ = () => !!S.coax.sideA?.kind;
  /** Число каналов HFM из БД.КОАКС у концов карты; 0 — концов HFM нет или в справочнике числа нет. */
  const hfmChannels_ = () => Math.max(0, ...(["A", "B"] as const).map((side) => (S.coax[side === "A" ? "sideA" : "sideB"]?.kind === "hfm" && coaxRecForSide_(side)?.channels) || 0));
  const newHfm_ = () => !!S.coax.fakraTwoEnds && [S.coax.sideA, S.coax.sideB].some((end) => end?.kind === "hfm");
  // Новая карта HFM: число справочника — как есть, и меньше записанного в форме; нет его ни там, ни в форме — четыре. Прежние карты: большее из двух, как собраны.
  const coaxCables_ = () => (newHfm_() && hfmChannels_()) || Math.max(1, Math.round(S.coax.cables || (newHfm_() ? HFM_CABLES_ : 1)),
    ...(["A", "B"] as const).map((side) => coaxRecForSide_(side)?.channels || 1));
  const coaxBomTtk_ = () => {
    const first = comps().find((x) => /ттк/i.test(`${x.type || ""} ${x.name || ""}`));
    return (S.coax.fakraCutStrip ? sumCoaxMaterial(comps(), first) : first) || null;
  };
  /** Меток «Маркировка» в составе (под ТУТ); нет — по КД 3 на изделие, как в 122663 (владелец 25.10: «Маркировка ×3»). */
  const coaxFakraMarks_ = () => {
    if (S.coax.marks?.length) return S.coax.marks.reduce((n, mark) => n + (mark.scope === "assembly" ? 1 : coaxCables_()), 0);
    const n = comps().filter((x) => /маркировк/i.test(x.type || "")).reduce((sum, x) => sum + (Number(String(x.qty).replace(",", ".")) || 0), 0);
    return (n > 0 ? Math.round(n) : 3) * coaxCables_();
  };
  function coaxCableDiaLookup_() {
    const t = (D.coaxCableDia && D.coaxCableDia.byCable) || {};
    return t[String(coaxBomCable_()).toLowerCase().replace(/[\s-]/g, "")] || null;
  }
  // Диаметры — только у кабеля (владелец 16.10.2026: «разъём тянет L1–L3, а провод — свои данные»): разделка берёт
  // D1–D3 из СПР.КАБ по кабелю из BOM; нет строки у кабеля — D нет («—»), запись разъёма D не даёт. L1–L3, L± — у разъёма.
  function coaxDia_() {
    const dia = coaxCableDiaLookup_();
    return { d1: (dia && dia.d1) || "", d2: (dia && dia.d2) || "", d3: (dia && dia.d3) || "" };
  }
  function matchCoaxRec_(art: string, pin: string, shield: string) {
    if (!art) return null;
    const a = coaxNorm_(art);
    let cands = (D.coaxRecords || []).filter((r) => coaxNorm_(r.connArticle) === a || coaxNorm_(r.article) === a);
    if (!cands.length) return null;
    const cable = coaxBomCable_();
    if (cable) { const w = cands.filter((r) => coaxNorm_(r.wire) === coaxNorm_(cable)); if (w.length) cands = w; }
    if (pin) { const p = cands.filter((r) => r.pinType && coaxNorm_(r.pinType).indexOf(coaxNorm_(pin)) >= 0); if (p.length) cands = p; }
    if (shield) { const sf = cands.filter((r) => r.shieldType && coaxNorm_(r.shieldType).indexOf(coaxNorm_(shield)) >= 0); if (sf.length) cands = sf; }
    return cands[0] || null;
  }
  function coaxRecForSide_(side: Side) {
    const s = side === "A" ? S.coax.sideA : S.coax.sideB;
    if (!s) return null;
    return matchCoaxRec_(s.art, side === "A" ? S.coax.pinA : S.coax.pinB, coaxShieldOf_(side));
  }
  /** Тип экрана стороны: В — свой (`shieldB`), пусто — как у А. */
  function coaxShieldOf_(side: Side): string {
    const raw = side === "B" ? S.coax.shieldB || S.coax.shield : S.coax.shield;
    return coaxShieldKind_(raw) || raw;
  }
  function isCoaxAssembly_() {
    if (coaxFakra_()) return true;
    if (S.coax.sideA && matchCoaxRec_(S.coax.sideA.art, "", "")) return true;
    if (S.coax.sideB && matchCoaxRec_(S.coax.sideB.art, "", "")) return true;
    const recWires = new Set((D.coaxRecords || []).map((r) => coaxNorm_(r.wire)).filter(Boolean));
    const coaxRe = /коакс|coax|\bRG[\s-]?\d/i;
    return comps().some((c) => {
      if (coaxRe.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`)) return true;
      const n = coaxNorm_(c.art) || coaxNorm_(c.name);
      return !!n && recWires.has(n);
    });
  }
  function asmLenFromName_() {
    const asmName = Object.values(D.assemblyInfo || {}).map((v) => String(v)).join(" ");
    const lens = [...asmName.matchAll(/(?:^|[^\d,.])(\d+)\s*(?:мм|mm)(?![\d²])/gi)].map((m) => parseDecimal_(m[1]));
    if (lens.length) return Math.max(...lens);
    const noParens = asmName.replace(/\([^)]*\)/g, " ");
    const ms = [...noParens.matchAll(/(?:^|[^\d,.\wа-яё])(\d+(?:[.,]\d+)?)\s*(?:m|м)(?![a-zа-яё\d²])/gi)].map((m) => Math.round(parseDecimal_(m[1]) * 1000));
    if (ms.length) return Math.max(...ms);
    const ccw = /\bccw[\s-]*(\d+(?:[.,]\d+)?)/i.exec(asmName);
    return ccw ? Math.round(parseDecimal_(ccw[1]) * 1000) : 0;
  }
  function calcCutLengths_(wires: Comp[]) {
    const norm = (s: string) => String(s || "").toLowerCase().replace(/["«»\s]/g, "");
    const loose = (s: string) => String(s || "").toLowerCase().replace(/[х×�]/g, "x").replace(/["«»]/g, "");
    const words = (s: string) => loose(s).split(/\s+/).filter(Boolean);
    const cuts = (D.calcOps || []).filter((o) => /^CUT_(WIRE|COAX)/i.test(o.code) && o.comp);
    const exact = (w: Comp, o: CalcOp) => [norm(w.art), norm(w.name)].filter(Boolean).includes(norm(o.comp));
    const within = (w: Comp, o: CalcOp) => words(o.comp).every((t) => loose(w.art + " " + w.name).includes(t));
    const out: Record<string, number> = {};
    wires.forEach((w) => {
      const mine = cuts.filter((o) => exact(w, o) || (!wires.some((x) => exact(x, o)) && within(w, o) && wires.filter((x) => within(x, o)).length === 1));
      const lens = [...new Set(mine.map(calcCutMm_).filter((v) => v > 0))];
      if (lens.length === 1) out[w.id] = lens[0];
    });
    return out;
  }
  function coaxInfo(side: Side) {
    const s = side === "A" ? S.coax.sideA : S.coax.sideB;
    const rec = s ? coaxRecForSide_(side) : null;
    if (!s) return { text: "", rec, missing: false };
    if (rec) {
      const dia = coaxDia_();
      const dims = ["D1:" + (dia.d1 || "—"), "D2:" + (dia.d2 || "—"), "D3:" + (dia.d3 || "—"), "L1:" + (rec.l1 || "—"), "L2:" + (rec.l2 || "—"), "L3:" + (rec.l3 || "—")];
      return { text: `✓ ${rec.type || ""} · ${rec.wire || ""} · ${dims.join(" ")}`, rec, missing: false };
    }
    return { text: `⚠ «${s.art}» нет в БД.КОАКС — добавьте ниже`, rec, missing: true };
  }
  /** Ø оболочки коакс-кабеля, мм: D3 из СПР.КАБ по кабелю, иначе Ø из таблицы проводов; 0 — неизвестен. */
  function coaxCableOuterMm_() {
    const d3 = parseDecimal_(String(coaxDia_().d3 || "")) || 0;
    return d3 > 0 ? d3 : Number(lookupWireDia_(coaxBomCable_())) || 0;
  }
  /** Станок по Ø кабеля: тонкий (до 5,5 мм, как в карточке CUT_COAX+2strip) — малый, толще или Ø неизвестен — большой. */
  function coaxMachineAuto_(): CoaxMachineKey {
    return rotaryMachineByDia(coaxCableOuterMm_()) || "big";
  }
  const coaxMachine_ = (): CoaxMachineKey => S.coax.machine || coaxMachineAuto_();
  /** Операции сборки с концами FAKRA / HFM по документам изготовителя (Rosenberger MA_59V059 прямой герметичный, MA_59V065
   *  угловой, MA_AMV003 HFM; Amphenol 2FA1 — пайка жилы в пин, ТТК на гильзе). Оснастка — в специализированных картах;
   *  герметизация остаётся без неё до получения MA_59V111. Размеры разделки X/Y/Z — из БД.КОАКС по главной детали. */
  function getActiveOpsFakra_(): OpSpec[] {
    const ends = ([["A", S.coax.sideA], ["B", S.coax.sideB]] as Array<[Side, CoaxSide]>).filter((e): e is [Side, NonNullable<CoaxSide>] => !!e[1]);
    const cables = coaxCables_();
    const x = (n: number) => (n > 1 ? ` ×${n}` : "");
    const part = (end: NonNullable<CoaxSide>, role: FakraPart["role"]) => (end.parts || []).filter((p) => p.role === role);
    const withParts = (list: FakraPart[]): Partial<OpSpec> => (list.length ? { parts: list.map((p) => ({ art: p.art, name: p.name, qty: p.qty })) } : {});
    const ops: OpSpec[] = [];
    const machineSides = ends.filter(([, end]) => S.coax.fakraCutStrip && !!end.kind).map(([sd]) => sd);
    const flow = machineSides.length === ends.length && machineSides.length > 0;
    const tape = S.coax.markMaterial === "tape";
    const tutOn = tape ? !!S.coax.markProtect : S.coax.tutEnabled && !!bomTut_();
    const marks = coaxFakraMarks_();
    if (machineSides.length) {
      ops.push({ type: "coaxCut", opKey: flow ? "coaxFakraCutStrip" : "coaxCutStrip", units: cables,
        label: `Резка с разделкой (${machineSides.map(endRu_).join(" и ")})`,
        tmplHint: "CUT_COAX+2strip", machine: COAX_MACHINES[coaxMachine_()].model, stripSides: machineSides });
    } else ops.push({ type: "coaxCut", opKey: "coaxCut", label: `Резка кабеля${x(cables)}`, units: cables,
      tmplHint: hasOperation_(COAX_CUT_CODE_) ? COAX_CUT_CODE_ : "CUT_WIRE_auto", tmplWant: COAX_CUT_CODE_ });
    if (tape) ops.push(coaxLabelPrint_());
    if (tutOn) {
      const markCode = hasTemplateCode_(MARK_CUT_CODE_) ? MARK_CUT_CODE_ : "CUT_TUT_short";
      ops.push({ type: "coaxCutTut", opKey: tape ? "coaxProtectCut" : "coaxCutTut",
        label: `${tape ? "Резка прозрачной ТУТ" : "Печать меток и резка ТУТ под маркировку"}${x(marks)}`, units: marks,
        tmplHint: tape ? "CUT_TUT_short" : markCode, ...(tape ? { protective: true } : { tmplWant: MARK_CUT_CODE_ }),
        ...(!tape && S.coax.marks ? { coaxMarks: S.coax.marks } : {}) });
      ops.push({ type: "coaxInsTut", opKey: tape ? "coaxProtectIns" : "coaxInsTut",
        label: `${tape ? "Надеть прозрачную ТУТ и сдвинуть к середине" : "Монтаж ТУТ под маркировку"}${x(marks)}`, units: marks,
        tmplHint: "INS_TUT", ...(tape ? { protective: true } : {}) });
    }
    // Each end keeps its assembly block and component allocation; coaxSideStrip belongs to that end, not the cut-cable block.
    // The new straight recipe puts cap, seal and ferrule on the stripped cable in that order.
    // New HFM: full machine strip, then support-sleeve crimp (technologist override, 16.11).
    // Saved recipes without fakraCutStrip retain PREP and partial STRIP unchanged.
    const prepLabel: Record<FakraKind, string> = { straight: "Подготовить гильзу, уплотнитель и крышку", angled: "Надеть гильзу",
      bulkhead: "Надеть ТТК, гильзу и шайбу", hfm: "Подготовить опорные гильзы" };
    const ttk = coaxBomTtk_();
    const ttkEnds = ends.filter(([, e]) => e.kind === "bulkhead").length;
    const side = endRu_;
    ends.forEach(([sideKey, end]) => {
      const n = end.kind === "hfm" ? cables : 1;
      const cards = FAKRA_CARDS_[end.kind!];
      const sd = side(sideKey);
      const main = withParts(part(end, "main")), housing = withParts(part(end, "housing"));
      const onParts: Array<{ art: string; name: string; qty: number; unit?: string }> = [...part(end, "seal"), ...part(end, "cap")]
        .map((p) => ({ art: p.art, name: p.name, qty: p.qty }));
      if (ttk && end.kind === "bulkhead") {
        const qty = (Number(String(ttk.qty).replace(",", ".")) || 0) / ttkEnds;
        onParts.push({ art: ttk.art || ttk.name, name: ttk.name || "", qty: Math.round(qty * 1e6) / 1e6, unit: "М." });
      }
      if (S.coax.fakraCutStrip && end.kind === "hfm") {
        ops.push({ type: "coaxSupportCrimp", side: sideKey, opKey: "coaxSupportCrimp" + sideKey, units: n,
          tmplHint: cards.support!, label: `Обжим опорной гильзы HFM${x(n)} (${sd})` });
      } else ops.push({ type: "coaxInsSleeve", side: sideKey, opKey: "coaxInsSleeve" + sideKey, units: n, tmplHint: cards.prep,
        label: `${flow && end.kind === "straight" ? "Надеть крышку, уплотнитель и гильзу" : prepLabel[end.kind!]}${x(n)} (${sd})`, ...(onParts.length ? { parts: onParts } : {}) });
      if (!machineSides.includes(sideKey)) ops.push({ type: "coaxStrip", side: sideKey, opKey: FAKRA_STRIP_KEY_ + sideKey, label: `Разделка коаксиала${x(n)} (${sd})`, units: n, tmplHint: cards.strip });
      if (end.kind === "bulkhead") {
        ops.push({ type: "coaxPin", side: sideKey, opKey: "coaxPin" + sideKey, label: `Пайка жилы в центральный контакт (${sd})`, tmplHint: cards.pin, ...main });
        ops.push({ type: "coaxHousing", side: sideKey, opKey: "coaxInsert" + sideKey, label: `Вставка контакта в корпус (${sd})`, tmplHint: cards.contact });
        ops.push({ type: "coaxShield", side: sideKey, opKey: "coaxShield" + sideKey, label: `Обжим гильзы экрана (${sd})`, tmplHint: cards.shield });
        ops.push({ type: "coaxHeat", side: sideKey, opKey: "coaxHeatTtk" + sideKey, label: `Усадка ТТК на гильзе (${sd})`, tmplHint: cards.heat });
        return;
      }
      ops.push({ type: "coaxPinCrimp", side: sideKey, opKey: "coaxPinCrimp" + sideKey, units: n, label: `Обжим центрального контакта${x(n)} (${sd})`,
        tmplHint: cards.pin, ...main });
      const insertLabel = end.kind === "angled" ? "Вставка в корпус, контроль пина в окне"
        : end.kind === "hfm" ? `Вставка контактов в металлические корпуса${x(n)}` : "Вставка контакта в металлический корпус, утопание 0,18…0,68 мм";
      ops.push({ type: "coaxHousing", side: sideKey, opKey: "coaxInsert" + sideKey, units: n, label: `${insertLabel} (${sd})`, tmplHint: cards.contact });
      ops.push({ type: "coaxShield", side: sideKey, opKey: "coaxShield" + sideKey, units: n, tmplHint: cards.shield,
        label: `Обжим гильзы экрана${x(n)} (${sd})` });
      if (end.kind === "angled") ops.push({ type: "coaxCapCrimp", side: sideKey, opKey: "coaxCapCrimp" + sideKey, label: `Запрессовать крышку (${sd})`, tmplHint: cards.cap, cat: "Опрессовка крышки коакс" });
      // CPA is named only once its order is defined (svod 17.11); the sealed straight housing click is not a confirmed criterion.
      const body = end.kind === "hfm" ? "Установка в корпус QUAD и вторичная фиксация" : end.kind === "angled" ? "Корпус и вторичная фиксация" : "Установка в пластмассовый корпус";
      ops.push({ type: "coaxHousing", side: sideKey, opKey: "coaxBody" + sideKey, label: `${body} (${sd})`, tmplHint: cards.housing, ...housing });
      if (end.kind === "straight") ops.push({ type: "coaxCapScrew", side: sideKey, opKey: "coaxSealCap" + sideKey, label: `Уплотнитель и крышка (${sd})`, tmplHint: cards.seal, noTooling: true });
    });
    if (flow) {
      const prep = ops.filter((op) => op.type === "coaxInsSleeve");
      const rest = ops.filter((op) => op.type !== "coaxInsSleeve");
      const at = rest.findIndex((op) => !!op.side);
      rest.splice(at < 0 ? rest.length : at, 0, ...prep);
      ops.splice(0, ops.length, ...rest);
    }
    if (tape) {
      const label: OpSpec = { type: "coaxInsTut", opKey: "coaxInsLabel", label: `Наклейка этикеток маркировки${x(marks)}`,
        units: marks, tmplHint: "INS_MARK_LABEL", markMaterial: "tape", markPhase: "install", coaxMarks: S.coax.marks };
      const at = flow ? ops.findIndex((op) => !!op.side && op.type !== "coaxInsSleeve") : ops.findIndex((op) => !!op.side);
      ops.splice(at < 0 ? ops.length : at, 0, label);
    }
    if (tutOn) ops.push({ type: "coaxHeat", opKey: "coaxHeat", label: `${tape ? "Усадка прозрачной ТУТ на этикетках" : "Усадка ТУТ под маркировку"}${x(marks)}`,
      units: marks, tmplHint: "HEAT_TYT_short", ...(tape ? { protective: true } : {}) });
    appendConnColor_(ops);
    // Контроль КСВН — режим вкладки по умолчанию («каждое изделие»), как у остальных сборок с двумя разъёмами.
    const vswr = coaxVswrControl_(S.coax);
    if (S.coax.sideB && vswr?.mode !== "none") ops.push({ type: "coaxVswr", opKey: "coaxVswr", tmplHint: "CTRL_VSWR_coax",
      label: vswr?.mode === "sample" ? `Контроль КСВН — выборочно 1 из ${vswr.every}` : "Контроль КСВН", ...(vswr ? { vswrControl: vswr } : {}) });
    return ops;
  }
  function appendConnColor_(ops: OpSpec[]) {
    const color = S.coax.connColor;
    if (!color || color.method === "none" || !color.color) return;
    const count = Number(!!S.coax.sideA) + Number(!!S.coax.sideB);
    ops.push({ type: "coaxConnColor", opKey: "coaxConnColor", units: count, connColor: color,
      label: `Цветовая маркировка разъёмов — ${color.color}${color.code ? ` (${color.code})` : ""} ×${count}`,
      tmplHint: { paint: "MARK_CONN_PAINT", laser: "MARK_CONN_LASER", tape: "MARK_CONN_TAPE" }[color.method] });
  }
  function coaxLabelPrint_(): OpSpec {
    const marks = coaxFakraMarks_();
    const tube = !isFakra_() && S.coax.markMaterial !== "tape";
    const only = S.coax.marks?.length === 1 && S.coax.marks[0].serial;
    const what = tube ? (only ? "маркировочной трубки заводского номера" : "маркировочных трубок") : only ? "этикетки заводского номера" : "этикеток";
    return { type: "coaxCutTut", opKey: "coaxPrintLabel", label: `Печать ${what}${marks > 1 ? ` ×${marks}` : ""}`, units: marks,
      tmplHint: tube ? MARK_CUT_CODE_ : "PRINT_MARK_LABEL", markMaterial: tube ? "tube" : "tape", markPhase: "print",
      ...(tube ? { printedTube: true } : {}), coaxMarks: S.coax.marks };
  }
  function getActiveOpsCoax_(): OpSpec[] {
    if (isFakra_()) return getActiveOpsFakra_();
    if (!S.coax.sideA) return [];
    const sideB = !!S.coax.sideB;
    const pinA = S.coax.pinA;
    const pinB = sideB ? S.coax.pinB : "";
    const pinHint = (p: string) => (p === "внутри корпуса" ? "SDR_COAX_pin_R/A" : "SDR_COAX_pin");
    const ops: OpSpec[] = [];
    const nSides = sideB ? 2 : 1;
    const x = (n: number) => (n > 1 ? ` ×${n}` : "");
    const tape = S.coax.markMaterial === "tape";
    // Заводской номер на трубке (владелец 27.11): напечатанная маркировочная трубка в середине, вместо этикетки.
    const tube = !tape && !!S.coax.serialMark && !!S.coax.marks?.length;
    const printed = tape || tube;
    const tutOn = printed ? !!S.coax.markProtect : S.coax.tutEnabled;
    // С номером ТУТ на концах из состава остаётся своей трубкой рядом с прозрачной защитной (раньше лента её заменяла).
    const endTut = !!S.coax.serialMark && S.coax.tutEnabled && !!coaxEndTutComp_();
    const cables = coaxCables_();
    const marks = printed ? coaxFakraMarks_() : nSides * cables;
    const ends = nSides * cables;
    // Резка и разделка — до всего остального (владелец 14.10): либо резка с разделкой на роторном станке одной
    // операцией, либо резка, разделка А, разделка В; резка ТУТ — после них.
    const stripB = sideB || S.coax.stripB;
    // Сторона В в подписях коаксиала — латинская «B» (так собирались выданные карты); правила 7 — «Б».
    const sdName = (sd: Side) => (sd === "B" ? (lettersAB_() ? "Б" : "B") : "А");
    if (S.coax.stripMode !== "separate") {
      const machine = COAX_MACHINES[coaxMachine_()];
      ops.push({ type: "coaxCut", opKey: "coaxCutStrip", cat: "Резка с разделкой",
        label: sideB ? `Резка с разделкой (${bothRu_()})` : stripB ? `Резка с разделкой (А) и зачисткой (${endRu_("B")})` : "Резка с разделкой (А)",
        tmplHint: stripB ? "CUT_COAX+2strip" : "CUT_COAX+1strip", machine: machine.model, stripSides: stripB ? ["A", "B"] : ["A"] });
    } else {
      // Своя карта резки коаксиала (CUT_COAX_auto); пока её или строки БД.ОП нет — прежняя карта провода с пометкой.
      ops.push({ type: "coaxCut", opKey: "coaxCut", label: "Резка кабеля",
        tmplHint: hasOperation_(COAX_CUT_CODE_) ? COAX_CUT_CODE_ : "CUT_WIRE_auto", tmplWant: COAX_CUT_CODE_ });
      ops.push({ type: "coaxStrip", side: "A", opKey: "coaxStripA", label: "Разделка коаксиала (А)", tmplHint: "STRIP_COAX_auto" });
      if (sideB) ops.push({ type: "coaxStrip", side: "B", opKey: "coaxStripB", label: `Разделка коаксиала (${sdName("B")})`, tmplHint: "STRIP_COAX_auto" });
      else if (S.coax.stripB) ops.push({ type: "coaxStrip", side: "B", opKey: "coaxStripB", label: `Зачистка стороны ${sdName("B")} (голый конец)`, tmplHint: "STRIP_COAX_auto" });
    }
    if (printed) ops.push(coaxLabelPrint_());
    if (tutOn) ops.push({ type: "coaxCutTut", opKey: printed ? "coaxProtectCut" : "coaxCutTut", label: `Резка ${printed ? "прозрачной " : ""}ТУТ${x(marks)}`, units: marks, tmplHint: "CUT_TUT_short", ...(printed ? { protective: true } : {}) });
    if (endTut) ops.push({ type: "coaxCutTut", opKey: "coaxCutTut", label: `Резка ТУТ${x(ends)}`, units: ends, tmplHint: "CUT_TUT_short", endTut: true });
    const pinOp = (sd: Side, pin: string): OpSpec => ({ type: "coaxPin", side: sd, opKey: "coaxPin" + sd, label: `Пайка центрального контакта (${sdName(sd)})`, tmplHint: pinHint(pin) });
    // Обжимной центральный контакт (владелец 19.10) — опрессовка на жилу своей операцией, не пайка. Только своя карта
    // PRS_PIN_coax (свод 708К. 4/5): карта обжима экрана PRS_SLEEVE_coax давала пину инструкцию и матрицу HEX гильзы.
    // Нет карты — сборка остановлена (fakraTemplateProblem_), а не подмена.
    const crimpOp = (sd: Side): OpSpec => ({ type: "coaxPinCrimp", side: sd, opKey: "coaxPinCrimp" + sd,
      label: `Опрессовка центрального контакта (${sdName(sd)})`,
      tmplHint: COAX_PIN_CRIMP_CODE_, tmplWant: COAX_PIN_CRIMP_CODE_ });
    // Цанговый центральный контакт (владелец 16.10, «не требует пайки») — пайки пина нет, жилу зажимает корпус.
    const pushPin = (sd: Side, pin: string) => {
      if (pin === COAX_PIN_CRIMP) ops.push(crimpOp(sd));
      else if (pin !== COAX_PIN_COLLET) ops.push(pinOp(sd, pin));
    };
    const housingLabel = (sd: Side, pin: string) => `Монтаж корпуса (${sdName(sd)})${pin === COAX_PIN_COLLET ? " — цанговый контакт, без пайки" : ""}`;
    const insTutOp = (): OpSpec | null => (tutOn ? { type: "coaxInsTut", opKey: printed ? "coaxProtectIns" : "coaxInsTut",
      label: tube ? `Надвинуть прозрачную ТУТ на маркировочную трубку${x(marks)}` : `Монтаж ${printed && S.coax.serialMark ? "прозрачной " : ""}ТУТ${x(marks)}`,
      units: marks, tmplHint: "INS_TUT", ...(printed ? { protective: true } : {}) } : null);
    const shieldA = coaxShieldOf_("A"), shieldB = sideB ? coaxShieldOf_("B") : "";
    const sidesOf = (kind: string) => (["A", "B"] as Side[]).filter((sd) => (sd === "A" ? shieldA : shieldB) === kind);
    const clampSides = sidesOf(COAX_SHIELD_CLAMP), solderSides = sidesOf("пайка");
    // Обжим — всё, что не пайка и не прижим (прежнее поведение: тип по умолчанию «обжим»).
    const nCrimp = (["A", ...(sideB ? ["B"] : [])] as Side[]).filter((sd) => !clampSides.includes(sd) && !solderSides.includes(sd)).length;
    const nClamp = clampSides.length;
    // «Надеть» (владелец 19.10): на обжимной стороне — втулка экрана, на прижимной — гайка, шайба и уплотнитель; одной операцией на обе стороны.
    const crimpSides = (["A", ...(sideB ? ["B"] : [])] as Side[]).filter((sd) => !clampSides.includes(sd) && !solderSides.includes(sd));
    const putOnLabel = !nClamp ? `Монтаж втулки экрана${x(nCrimp)}`
      : !nCrimp ? `Надеть гайку, шайбу, уплотнитель и зажимное кольцо${x(nClamp)}`
        : `Надеть втулку экрана (${crimpSides.map(sdName).join(", ")}) и гайку, шайбу, уплотнитель, зажимное кольцо (${clampSides.map(sdName).join(", ")})`;
    const sleeveOp = (): OpSpec => ({ type: "coaxInsSleeve", opKey: "coaxInsSleeve", label: putOnLabel, units: nCrimp + nClamp, tmplHint: "INS_SLEEVE_coax",
      ...(nClamp ? { clampSides } : {}) });
    const hasSleeve = nCrimp + nClamp > 0;
    const angledB = sideB && pinB === "внутри корпуса";
    const pushTut = () => {
      // Трубка с номером — до корпусов (после монтажа разъёмов её не надеть): надеть, усадить, затем надвинуть на неё
      // прозрачную ТУТ; прозрачная усаживается своей операцией в конце.
      if (tube) {
        ops.push({ type: "coaxInsTut", opKey: "coaxInsMarkTube", label: `Надеть маркировочную трубку в середину${x(marks)}`, units: marks,
          tmplHint: "INS_TUT", markMaterial: "tube", markPhase: "install", printedTube: true, coaxMarks: S.coax.marks });
        ops.push({ type: "coaxHeat", opKey: "coaxHeatMarkTube", label: `Усадка маркировочной трубки${x(marks)}`, units: marks,
          tmplHint: "HEAT_TYT_short", markMaterial: "tube", printedTube: true,
          // Усаживается напечатанная трубка (кассета принтера), не ТУТ состава — температура по ней, пока не задана.
          shrinkMaterials: [{ art: "", name: MARK_TUBE_PRINTED_ }] });
      }
      const o = insTutOp(); if (o) ops.push(o);
      if (endTut) ops.push({ type: "coaxInsTut", opKey: "coaxInsTut", label: `Монтаж ТУТ${x(ends)}`, units: ends, tmplHint: "INS_TUT", endTut: true });
    };
    if (angledB) {
      pushPin("A", pinA); pushTut(); if (hasSleeve) ops.push(sleeveOp()); ops.push(pinOp("B", pinB));
    } else {
      pushPin("A", pinA); if (sideB) pushPin("B", pinB); pushTut(); if (hasSleeve) ops.push(sleeveOp());
    }
    // Прижимной экран — одна операция «Монтаж корпуса с прижимом»: оплётка по конусу, корпус, гайка. Карта — ERP-шаблон, пока его нет — карта корпуса.
    if (tape) ops.push({ type: "coaxInsTut", opKey: "coaxInsLabel", label: `Наклейка этикеток маркировки${x(marks)}`,
      units: marks, tmplHint: "INS_MARK_LABEL", markMaterial: "tape", markPhase: "install", coaxMarks: S.coax.marks });
    const clampHousing = (sd: Side, pin: string): Partial<OpSpec> => (clampSides.includes(sd)
      ? { label: `Монтаж корпуса с прижимом (${sdName(sd)})${pin === COAX_PIN_COLLET ? " — цанговый контакт, без пайки" : ""}`,
          tmplHint: hasTemplateCode_(CLAMP_HOUSING_CODE_) ? CLAMP_HOUSING_CODE_ : "INS_housing_COAX", tmplWant: CLAMP_HOUSING_CODE_ } : {});
    if (pinA !== "внутри корпуса") ops.push({ type: "coaxHousing", side: "A", opKey: "coaxHousingA", label: housingLabel("A", pinA), tmplHint: "INS_housing_COAX", ...clampHousing("A", pinA) });
    if (sideB && pinB !== "внутри корпуса") ops.push({ type: "coaxHousing", side: "B", opKey: "coaxHousingB", label: housingLabel("B", pinB), tmplHint: "INS_housing_COAX", ...clampHousing("B", pinB) });
    solderSides.forEach((sd) => ops.push({ type: "coaxSolderShield", side: sd, opKey: "coaxSolderShield" + sd, label: `Пайка экрана (${sdName(sd)})`, tmplHint: "SDR_COAX_housing" }));
    if (nCrimp > 0) ops.push({ type: "coaxShield", opKey: "coaxShield", label: `Опрессовка втулки экрана${x(nCrimp)}`, units: nCrimp, tmplHint: "PRS_SLEEVE_coax" });
    if (endTut) ops.push({ type: "coaxHeat", opKey: "coaxHeatTut", label: `Усадка ТУТ${x(ends)}`, units: ends, tmplHint: "HEAT_TYT_short", endTut: true });
    if (tutOn) ops.push({ type: "coaxHeat", opKey: "coaxHeat", label: `${tube ? "Усадка прозрачной ТУТ на маркировочной трубке" : tape ? "Усадка прозрачной ТУТ на этикетках" : "Усадка ТУТ"}${x(marks)}`, units: marks, tmplHint: "HEAT_TYT_short", ...(printed ? { protective: true } : {}) });
    const caps: Record<string, number> = {};
    ([["A", pinA, S.coax.coverA], ["B", sideB ? pinB : "", S.coax.coverB]] as const).forEach(([, pin, cover]) => {
      if (pin !== "внутри корпуса") return;
      if (cover) caps[cover] = (caps[cover] || 0) + 1;
    });
    if (caps["обжим"]) ops.push({ type: "coaxCapCrimp", opKey: "coaxCapCrimp", units: caps["обжим"], label: `Монтаж крышки (обжим)${x(caps["обжим"])}`, cat: "Опрессовка крышки коакс" });
    if (caps["винт"]) ops.push({ type: "coaxCapScrew", opKey: "coaxCapScrew", units: caps["винт"], label: `Монтаж крышки (винт)${x(caps["винт"])}`, tmplHint: "INS_CAP" });
    // Контроль КСВН (владелец 22.10) — последней, только с разъёмами на обоих концах; норма — по комплектующим, на сервере.
    // Режим контроля (владелец 22.10): «Не проверять» — операции нет; выборочный — «1 из N» в подписи и в ЭТК.
    appendConnColor_(ops);
    const vswr = coaxVswrControl_(S.coax);
    if (sideB && vswr?.mode !== "none") ops.push({ type: "coaxVswr", opKey: "coaxVswr", tmplHint: "CTRL_VSWR_coax",
      label: vswr?.mode === "sample" ? `Контроль КСВН — выборочно 1 из ${vswr.every}` : "Контроль КСВН", ...(vswr ? { vswrControl: vswr } : {}) });
    const cableWork = new Set(["coaxCut", "coaxStrip", "coaxPin", "coaxPinCrimp", "coaxInsSleeve", "coaxShield", "coaxSolderShield"]);
    return cables > 1 ? ops.map((op) => {
      if (!cableWork.has(op.type)) return op;
      const units = (op.units || 1) * cables;
      return { ...op, units, ...(op.label ? { label: op.label.replace(/×\d+(?=\s*(?:\([АВБAB]\))?$)/, `×${units}`) } : {}) };
    }) : ops;
  }

  function topologyProblems_(): string[] {
    if (!S.topology) return [];
    const problems: string[] = [];
    if (!isComplex_() || S.topology.version !== 1) return ["Физическая топология версии 1 доступна только в сложной сборке."];
    if (S.branches?.some((b) => b.mode === "splice")) problems.push("Для физической топологии задайте ответвления отдельными отрезками и узлами сростков.");
    const validEnd = (e: WireEnd) => {
      const w = activeWires_().find((wire) => wire.idx === e.idx);
      return !!w && (e.side === "A" || e.side === "B") && Number.isInteger(e.unit) && e.unit >= 0 && e.unit < unitCount_(w) + shieldCount_(w);
    };
    const material = (ref: TopologyMaterial) => {
      if (!topologyMaterial_(ref).art.trim()) problems.push("Материал топологии не найден или не указан.");
    };
    const occupied = new Set<string>();
    for (const item of S.topology.ends || []) {
      const key = wireEndKey(item.end);
      if (!validEnd(item.end)) problems.push(`Конец ${key}: провод или жила не найдены.`);
      if (occupied.has(key)) problems.push(`Конец ${key} задан дважды.`);
      occupied.add(key);
      if ((S.splices || []).some((sp) => sp.ends.some((e) => sameWireEnd(e, item.end)))) problems.push(`Конец ${key} одновременно в сростке и на отдельной заделке.`);
      if (item.at.kind === "pin" && (!getCompById(epById_(item.at.epId)?.connId) || !Number.isInteger(item.at.pin) || item.at.pin < 1)) problems.push(`Конец ${key}: разъём или контакт не найдены.`);
      if (item.at.kind === "lug") {
        material(item.at.material);
        const wrong = numberInputProblem_(cutterStrip_(item.at.strip));
        if (!parseLengthVal_(item.at.strip) || !["ferrule", "lug", "tube"].includes(item.at.crimp)) problems.push(`Конец ${key}: укажите способ обжима и длину зачистки наконечника.`);
        else if (wrong) problems.push(`Конец ${key}, длина зачистки наконечника: ${wrong}.`);
      }
    }
    const joined = new Set<string>();
    for (const w of activeWires_()) for (let unit = 0; unit < unitCount_(w) + shieldCount_(w); unit++) for (const side of ["A", "B"] as const) {
      const end = { idx: w.idx, unit, side };
      if (!physicalOverride_(end) && !endJoined(S, w.idx, unit, side)
        && endpointsOnSide_(side).filter((ep) => parseCorePins_(ep.pins?.[w.idx])[unit] != null).length > 1) problems.push(`Конец ${wireEndKey(end)} назначен нескольким разъёмам — задайте отдельные отрезки.`);
      const at = physicalAt_(end);
      if (at.kind === "pin" && !getCompById(epById_(at.epId)?.connId)) problems.push(`Конец ${wireEndKey(end)}: разъём не найден в составе.`);
    }
    for (const sp of S.splices || []) {
      if (sp.ends.length < 2 || !S.spl.enabled) problems.push(`Сросток ${spliceName(S, sp)}: нужны два конца и включённая операция соединения.`);
      for (const end of sp.ends) {
        const key = wireEndKey(end);
        if (!validEnd(end) || joined.has(key)) problems.push(`Конец ${key}: неверный или повторный участник сростка.`);
        joined.add(key);
      }
    }
    const ids = new Set<string>();
    for (const tube of S.topology.tubes || []) {
      const target = tube.target;
      if (!tube.id.trim() || ids.has(tube.id)) problems.push("У каждой трубки должен быть свой непустой идентификатор.");
      ids.add(tube.id); material(tube.material);
      if (!Number.isFinite(tube.lengthMm) || tube.lengthMm <= 0 || !Number.isInteger(tube.count) || tube.count <= 0) problems.push(`Трубка ${tube.id}: длина и количество должны быть положительными.`);
      const sp = target.kind === "splice" ? (S.splices || []).find((s) => s.id === target.spliceId) : null;
      if (tube.target.kind === "splice" ? !sp : !validEnd(tube.target.end)) problems.push(`Трубка ${tube.id}: место установки не найдено.`);
      if (tube.target.kind === "cup") {
        const at = physicalAt_(tube.target.end);
        if (at.kind !== "pin" || epById_(at.epId)?.method !== "solder") problems.push(`Трубка ${tube.id}: чашка должна быть контактом паяльного разъёма.`);
      }
      if (tube.phase !== "preload" && tube.phase !== "afterJoin") problems.push(`Трубка ${tube.id}: фаза установки не задана.`);
      if (tube.phase === "preload") {
        const access = tube.preloadEnd || (tube.target.kind !== "splice" ? tube.target.end : null);
        if (!access || !validEnd(access) || (sp && !sp.ends.some((e) => sameWireEnd(e, access)))) problems.push(`Трубка ${tube.id}: укажите конец для предварительного надевания.`);
        if (access && tube.target.kind !== "splice" && (access.idx !== tube.target.end.idx || access.unit !== tube.target.end.unit)) problems.push(`Трубка ${tube.id}: конец надевания должен принадлежать тому же отрезку.`);
      }
    }
    return problems;
  }

  /** Adds physical stages after the legacy graph has finished rebuilding its tube operations.
   * Legacy operations retain their relative order. User ordering is a preference constrained by dependencies.
   * The opt-in route uses one block per operation so a preload cannot hide behind a closed connector block. */
  const endStripCard_ = (end: WireEnd) => ({ type: "stripCable", opKey: `end.${wireEndKey(end)}.strip`, tmplHint: STRIP_WIRE_CODE_, cat: "Разделка" });
  /** Зачистку под наконечник этого конца делает человек (выбрана ручная карта): поле и лист — как длину пишет справочник, хоть диапазоном. */
  const endStripByHand_ = (end: WireEnd) => !stripsByMachine_(endStripCard_(end));
  function topologyOps_(base: OpSpec[]): OpSpec[] {
    // Cable preparation is keyed by physical side, not by the side of its connector card.
    const kept = base.filter((o) => !/^(stripCable|stripCores|shield|idle)[AB]\d+$/.test(o.opKey));
    const ops = kept.map((o, i) => ({ ...o, dependsOn: i ? [kept[i - 1].opKey] : [] }));
    const dependencies = (op: OpSpec, keys: string[]) => { op.dependsOn = [...new Set([...(op.dependsOn || []), ...keys])]; };
    const cuts = (end: WireEnd) => ops.filter((op) => /^cutWire/.test(op.type)
      && (op.cutUnits ? op.cutUnits.some(([idx, unit]) => idx === end.idx && unit === end.unit) : op.wireIdxs?.includes(end.idx))).map((o) => o.opKey);
    const lugOps: OpSpec[] = [];
    for (const { end, at } of S.topology?.ends || []) {
      if (at.kind !== "lug") continue;
      const key = `end.${wireEndKey(end)}`, mat = topologyMaterial_(at.material), card = endStripCard_(end), len = stripsByMachine_(card) ? cutterStrip_(at.strip) : at.strip;
      const label = (mm: string) => `Зачистка под наконечник ${mat.art} — конец ${endRu_(end.side)}, ${mm} мм`;
      const strip: OpSpec = { ...card, label: label(len), physicalEnds: [end],
        wireIdxs: [end.idx], wireUnits: { [end.idx]: 1 },
        tutCount: 1, strip: { a: end.side === "A", b: end.side === "B", lenA: end.side === "A" ? len : "", lenB: end.side === "B" ? len : "" }, dependsOn: cuts(end),
        ...(len === at.strip ? {} : { was: { label: label(at.strip) } }) };
      lugOps.push(strip, { type: "prsTerm", opKey: `${key}.crimp`, tmplHint: lugCardCode_(at.crimp) || undefined, cat: "Опрессовка наконечников",
        label: `Опрессовка наконечника ${mat.art} — конец ${endRu_(end.side)}`, side: end.side, physicalEnds: [end], endMaterial: mat,
        termArt: mat.art, lugEnds: [{ idx: end.idx, units: 1 }], dependsOn: [strip.opKey] });
    }
    ops.push(...lugOps.map((o) => ({ ...o, dependsOn: o.dependsOn || [] })));
    const closures = (end: WireEnd) => {
      const at = physicalAt_(end);
      if (at.kind === "pin") return ops.filter((o) => o.epId === at.epId && ["prsTerm", "solderConn", "insTerm"].includes(o.type));
      if (at.kind === "splice") return ops.filter((o) => o.type === "splice" && o.spliceIds?.includes(at.spliceId));
      if (at.kind === "lug") return ops.filter((o) => o.type === "prsTerm" && o.physicalEnds?.some((e) => sameWireEnd(e, end)));
      return [];
    };
    for (const w of activeWires_().filter(isJacketedCable_)) for (const side of ["A", "B"] as const) {
      const ends = Array.from({ length: unitCount_(w) + shieldCount_(w) }, (_, unit): WireEnd => ({ idx: w.idx, unit, side }));
      const connected = ends.filter((e) => physicalAt_(e).kind !== "free");
      if (!connected.length) continue;
      const eps = S.endpoints.filter((ep) => physicalPinsAt_(ep, w).some((p) => p.end.side === side));
      const first = eps[0], key = `cable.${w.idx}.${side}`;
      const jacket = first ? epJacketMm_(first, w) : w.jacket || JACKET_STRIP_MM_;
      const cutKeys = [...new Set(ends.flatMap(cuts))];
      const stripped = S.rotor && ops.some((o) => cutKeys.includes(o.opKey) && (side === "A" ? !!o.strip?.lenA : !!o.strip?.lenB));
      const prep: OpSpec[] = [];
      const common = { side, physicalEnds: connected, wireIdxs: [w.idx], dependsOn: cutKeys };
      if (!stripped) prep.push({ ...common, type: "stripCable", opKey: `${key}.jacket`, cat: "Разделка",
        tmplHint: stripCableTmpl_(getCompById(w.compId), wireScreened_(w)), tutCount: Math.max(1, Math.round(w.qty)),
        label: `Разделка оболочки кабеля ${w.idx + 1}, конец ${endRu_(side)} — ${jacket} мм`,
        strip: { a: side === "A", b: side === "B", lenA: side === "A" ? jacket : "", lenB: side === "B" ? jacket : "" } });
      if (wireScreened_(w)) prep.push({ ...common, type: "stripCable", opKey: `${key}.shield`, cat: "Разделка",
        tmplHint: hasTemplateCode_(SHIELD_CODE_) ? SHIELD_CODE_ : "STRIP_CABLE_sheld", tutCount: shieldCount_(w),
        label: `Подготовка экрана кабеля ${w.idx + 1}, конец ${endRu_(side)}`, dependsOn: prep.length ? [prep[prep.length - 1].opKey] : cutKeys });
      const unused = cableEnds_(side).find((c) => c.w.idx === w.idx)?.unused || [];
      if (unused.length) prep.push({ ...common, type: "endCap", opKey: `${key}.idle`, cat: "Подготовка", tmplHint: "INS_END_CAP", tutCount: unused.length,
        physicalEnds: unused.map((unit) => ({ idx: w.idx, unit, side })),
        label: `Обрезка и изоляция незадействованных жил кабеля ${w.idx + 1}, конец ${endRu_(side)} — ${unused.length} шт`,
        dependsOn: prep.length ? [prep[prep.length - 1].opKey] : cutKeys });
      for (const ep of eps) {
        if (isRjEndpoint_(ep) || (ep.method === "crimp" && ep.otp)) continue;
        const own = physicalPinsAt_(ep, w).filter((p) => p.end.side === side && !isShieldPos_(w, p.end.unit)).map((p) => p.end);
        if (!own.length) continue;
        const card = topologyCoreCard_(ep, w, side), crimped = ep.method !== "solder";
        const len = crimped ? epStripFor_(ep, stripsByMachine_(card), [w]) : solderStripMm_(ep, stripsByMachine_(card));
        const title = (mm: string) => `Зачистка жил кабеля ${w.idx + 1}, конец ${endRu_(side)} — ${mm} мм`, label = title(len), was = title(crimped ? epStripLen_(ep, [w]) : solderStripWas_(ep));
        if (crimped) stripEps_.set(card.opKey, [{ ep, wires: [w] }]);
        prep.push({ ...common, ...card, physicalEnds: own, tutCount: own.length, wireUnits: { [w.idx]: own.length }, label,
          strip: { a: side === "A", b: side === "B", lenA: side === "A" ? len : "", lenB: side === "B" ? len : "" },
          dependsOn: prep.length ? [prep[prep.length - 1].opKey] : cutKeys, ...(was === label ? {} : { was: { label: was } }) });
      }
      // The cutting machine removes only the jacket; splice-bound cores need their own strip.
      const spliceCores = connected.filter((end) => !isShieldPos_(w, end.unit) && physicalAt_(end).kind === "splice");
      if (spliceCores.length) {
        const len = spliceStripMm(S);
        prep.push({ ...common, type: "stripCable", opKey: `${key}.cores.splice`, cat: "Разделка", tmplHint: "STRIP_WIRE",
          physicalEnds: spliceCores, tutCount: spliceCores.length, wireUnits: { [w.idx]: spliceCores.length },
          label: `Зачистка жил под сросток, кабель ${w.idx + 1}, конец ${endRu_(side)} — ${len} мм`,
          strip: { a: side === "A", b: side === "B", lenA: side === "A" ? len : "", lenB: side === "B" ? len : "" },
          dependsOn: prep.length ? [prep[prep.length - 1].opKey] : cutKeys });
      }
      if (prep.length) {
        const ready = prep[prep.length - 1].opKey;
        connected.flatMap(closures).forEach((o) => dependencies(o, [ready]));
        ops.filter((o) => o.opKey.startsWith("end.") && o.type === "stripCable" && o.physicalEnds?.some((e) => connected.some((c) => sameWireEnd(c, e))))
          .forEach((o) => dependencies(o, [ready]));
        ops.push(...prep.map((o) => ({ ...o, dependsOn: o.dependsOn || [] })));
      }
    }
    for (const tube of S.topology?.tubes || []) {
      const key = `tube.${tube.id}`, mat = topologyMaterial_(tube.material), len = String(tube.lengthMm);
      const target = tube.target;
      const targetEnds = target.kind === "splice" ? (S.splices || []).find((s) => s.id === target.spliceId)!.ends : [target.end];
      const joinedEnds = target.kind === "branch" ? [target.end, { ...target.end, side: target.end.side === "A" ? "B" as const : "A" as const }] : targetEnds;
      const targetOps = [...new Set(joinedEnds.flatMap(closures))];
      const access = tube.preloadEnd || targetEnds[0];
      const common = { tubePlacement: tube.id, physicalEnds: targetEnds, tutCount: tube.count, shrinkMaterials: [mat] };
      const cut: OpSpec = { ...common, type: "cutTut", opKey: `${key}.cut`, tmplHint: "CUT_TUT_short", cat: "Резка",
        label: `Резка трубки ${mat.art} — ${tube.count}×${len} мм`, tutArt: mat.art, tutName: mat.name,
        tutSegs: [{ len, count: tube.count }], tutParts: [{ ...mat, len, count: tube.count }], dependsOn: [] };
      ops.push({ ...cut, dependsOn: [] });
      let ready = cut.opKey;
      if (tube.phase === "preload") {
        ready = `${key}.preload`;
        const jacket = ops.filter((o) => o.opKey === `cable.${access.idx}.${access.side}.jacket` || o.opKey === `cable.${access.idx}.${access.side}.shield`);
        ops.push({ ...common, type: "insTut", opKey: ready, tmplHint: "INS_TUT", cat: "Монтаж",
          label: `Предварительно надеть трубку ${mat.art} — ${tube.count} шт`, physicalEnds: [access], dependsOn: [cut.opKey, ...cuts(access), ...jacket.map((o) => o.opKey)] });
        // Both ends are still accessible at preload; this also protects jumpers and closed splice branches.
        const other = { ...access, side: access.side === "A" ? "B" as const : "A" as const };
        [...new Set([...closures(access), ...closures(other), ...targetOps])].forEach((o) => dependencies(o, [ready]));
      }
      const position: OpSpec = { ...common, type: "insTut", opKey: `${key}.position`, tmplHint: "INS_TUT", cat: "Монтаж",
        label: `Установить трубку ${mat.art} на место — ${tube.count} шт`, dependsOn: [...new Set([ready, ...targetOps.map((o) => o.opKey), ...targetEnds.flatMap(cuts)])] };
      const shrink: OpSpec = { ...common, type: "heatTut", opKey: `${key}.shrink`, tmplHint: "HEAT_TYT_short", cat: "Усадка",
        label: `Усадка трубки ${mat.art} — ${tube.count} шт`, dependsOn: [position.opKey] };
      ops.push({ ...position, dependsOn: position.dependsOn! }, { ...shrink, dependsOn: shrink.dependsOn! });
      if (tube.target.kind === "cup") {
        const at = physicalAt_(tube.target.end);
        if (at.kind === "pin") ops.filter((o) => o.type === "insHousing" && o.epId === at.epId).forEach((o) => dependencies(o, [shrink.opKey]));
      }
    }
    const pending = applyOpOrder(ops, S.opOrder || []), ordered: OpSpec[] = [], done = new Set<string>();
    while (pending.length) {
      const i = pending.findIndex((op) => (op.dependsOn || []).every((key) => done.has(key)));
      if (i < 0) throw new Error("Невозможно упорядочить операции топологии: цикл или отсутствующая зависимость.");
      const [op] = pending.splice(i, 1);
      ordered.push(op); done.add(op.opKey);
    }
    // Explicit per-operation blocks keep all dependencies visible to the route consumer.
    const pf = (key: string) => `pf-topology-${key}`;
    const last = ordered.at(-1);
    const edges: PfEdge[] = ordered.flatMap((o) => (o.dependsOn || []).map((key) => ({ from: pf(key), to: pf(o.opKey), items: [] })));
    ordered.forEach((o) => { if (last && o !== last && !edges.some((e) => e.from === pf(o.opKey))) edges.push({ from: pf(o.opKey), to: pf(last.opKey), items: [] }); });
    graph_ = { blocks: ordered.map((o) => ({ key: pf(o.opKey), name: o.label, ...(o === last ? { final: true } : {}),
      ...(/^cut/.test(o.type) ? { kit: true } : {}) })), edges };
    return ordered.map((o) => ({ ...o, pf: pf(o.opKey) }));
  }

  // ── Маршрут межплатной / сложной сборки ──
  /** Finish covered labels after connector assembly, even when an older draft saved a different operation order. */
  function coaxFinishingOps_(ops: OpSpec[]): OpSpec[] {
    const colors = ops.filter((op) => op.type === "coaxConnColor");
    let rest = ops.filter((op) => op.type !== "coaxConnColor");
    const label = rest.find((op) => op.opKey === "coaxInsLabel");
    const heat = rest.find((op) => op.opKey === "coaxHeat" && op.protective);
    if (label && heat) {
      const checks = rest.filter((op) => op.type === "coaxVswr");
      rest = [...rest.filter((op) => op !== label && op !== heat && op.type !== "coaxVswr"), label, heat, ...checks];
    }
    return [...rest, ...colors];
  }
  /** Операции в порядке генератора, а поверх — свой порядок технолога (S.opOrder). */
  function getActiveOps(): OpSpec[] {
    if (S.tab === "rework") return reworkOps_();
    if (S.topology) {
      const problems = topologyProblems_();
      if (problems.length) throw new Error(problems.join("\n"));
    }
    const ops = autoOps();
    const ordered = topologyOn_() ? topologyOps_(ops) : applyOpOrder(ops, S.opOrder || [], lugStrips_);
    return (S.tab === "coax" ? coaxFinishingOps_(ordered) : ordered).map(withShrinkMaterials_);
  }
  const tubeMaterials_ = (items: Array<{ art?: string; name?: string } | null | undefined>) => items
    .filter((item): item is { art?: string; name?: string } => !!item)
    .map((item) => ({ art: item.art || "", name: item.name || item.art || "" }));

  function withShrinkMaterials_(op: OpSpec): OpSpec {
    if (op.shrinkMaterials) return op;
    if (!["cutTut", "insTut", "heatTut", "coaxCutTut", "coaxInsTut", "coaxHeat"].includes(op.type) || op.wrapKind) return op;
    let materials = op.tutParts?.map(({ art, name }) => ({ art, name }))
      || (op.tutArt || op.tutName ? tubeMaterials_([{ art: op.tutArt, name: op.tutName }]) : []);
    if (!materials.length) {
      if (op.type.startsWith("coax") && !op.markMaterial) {
        materials = tubeMaterials_([op.opKey.startsWith("coaxHeatTtk") ? coaxBomTtk_()
          : op.endTut ? coaxEndTutComp_()
            : S.coax.markMaterial === "tape" || op.protective ? coaxMarkDefaults(comps()).protect : coaxBomTut_()]);
      } else if (["insTut", "heatTut", "heatTutA", "heatTutB"].includes(op.opKey)) materials = tubeMaterials_(solderTuts_().length ? solderTuts_() : [bomTut_()]);
      else if (/^(insSpl|heatSpl)\d*$/.test(op.opKey)) materials = tubeMaterials_([spliceTube_()?.comp]);
      else if (op.opKey.startsWith("heatShr")) materials = tubeMaterials_([sleeveItems_().conn
        .find((item) => item.ep.side === op.side && endpointOrdinal_(item.ep) === op.ord)?.comp]);
      else if (op.opKey.startsWith("heatJs")) {
        const number = Number(op.opKey.match(/\d+$/)?.[0] || 1);
        materials = tubeMaterials_([sleeveItems_().jacket.filter((item) => item.side === op.side)[number - 1]?.comp]);
      } else if (op.opKey === "heatHs") materials = tubeMaterials_(sleeveItems_().harness.map((item) => item.comp));
    }
    return materials.length ? { ...op, shrinkMaterials: materials } : op;
  }
  function reworkOps_(): OpSpec[] {
    const r = S.rework || emptyRework();
    const ops: OpSpec[] = [{ type: "cutWire", opKey: "reworkCut", label: "Резка давальческого изделия", tmplHint: "CUT_WIRE_hand" }];
    const sides: Side[] = r.ends === "AB" ? ["A", "B"] : [r.ends];
    if (r.treatment !== "none") for (const side of sides) {
      ops.push({ type: "stripCable", opKey: `reworkStrip${side}`, side, label: `Зачистка конца ${endRu_(side)}`, tmplHint: "STRIP_WIRE",
        strip: { a: side === "A", b: side === "B", lenA: side === "A" ? r.stripLen : "", lenB: side === "B" ? r.stripLen : "" } });
      if (r.treatment === "tin") ops.push({ type: "tin", opKey: `reworkTin${side}`, side, label: `Лужение конца ${endRu_(side)}`, tmplHint: "SDR_tin", units: 1 });
    }
    if (r.mark) ops.push({ type: "insMark", opKey: "reworkMark", label: "Маркировка изделия", tmplHint: "INS_MARK", marks: markSpecs(r.markRows, D.components) });
    return ops;
  }
  function reworkConfig_(): Record<string, unknown> {
    const r = S.rework || emptyRework();
    const comp = D.components.find((c) => c.id === r.compId);
    const number = (value: string) => Number(value.trim().replace(",", "."));
    const input = { id: comp?.id || "", art: comp?.art || "", name: comp?.name || "", unit: "М." };
    return {
      mode: "rework", tab: "rework", assemblyIndex: findKey(/индекс/i), assemblyName: findKey(/наименование/i), partQty: number(r.quantity),
      rework: { input, cutLength: number(r.length), ends: r.ends, treatment: r.treatment, stripLength: r.stripLen, mark: r.mark },
      wires: [{ art: input.art, name: input.name, qty: 1, length: number(r.length) }],
      ops: reworkOps_().map((spec) => {
        const row = opRow(spec);
        return { type: spec.type, opKey: spec.opKey, label: spec.label, templateId: row.templateId, opNum: row.matched?.opNumber || "",
          tPrep: canonNumber_(row.times.tPrep), tOp: canonNumber_(row.times.tOp), tMachine: canonNumber_(row.times.tMachine),
          ...(spec.side ? { side: spec.side } : {}), ...(spec.strip ? { strip: spec.strip, tutCount: 1 } : {}),
          ...(spec.units ? { units: spec.units } : {}), ...(spec.marks ? { marks: spec.marks } : {}) };
      }),
    };
  }
  function reworkProblem_(): string {
    const r = S.rework || emptyRework();
    const positive = (value: string) => /^\d+(?:[.,]\d+)?$/.test(value.trim()) && Number.isFinite(Number(value.replace(",", "."))) && Number(value.replace(",", ".")) > 0;
    if (!D.components.some((c) => c.id === r.compId && (c.art || c.name))) return "Выберите входное давальческое изделие из состава.";
    if (!positive(r.length)) return "Укажите положительную длину реза в миллиметрах.";
    if (!positive(r.quantity) || !Number.isSafeInteger(Number(r.quantity.replace(",", ".")))) return "Укажите целое положительное количество готовых изделий.";
    if (!["A", "B", "AB"].includes(r.ends) || !["none", "strip", "tin"].includes(r.treatment)) return "Выберите обработку концов.";
    if (r.treatment !== "none" && (!positive(r.stripLen) || Number(r.stripLen.replace(",", ".")) * (r.ends === "AB" ? 2 : 1) > Number(r.length.replace(",", ".")))) return "Укажите длину зачистки в пределах длины реза.";
    if (r.mark && (!r.markRows.length || r.markRows.some((m) => {
      const material = markSpecs([m], D.components)[0]?.name || m.material;
      return !m.text.trim() || !m.material.trim() || !positive(m.qty) || (markIsTube(material) && !positive(m.len || ""));
    }))) return "Заполните надпись, материал, количество и длину трубки для каждой метки.";
    if (reworkOps_().some((spec) => !D.templates.some((t) => t.id === templateIdFor(spec)))) return "Выберите карточку для каждой операции доработки.";
    if (reworkOps_().some((spec) => !reworkTemplateFits(spec.type, D.templates.find((t) => t.id === templateIdFor(spec))!.title.split("|")[0].trim()))) return "Карточка не соответствует выбранной операции доработки.";
    return "";
  }
  const tubeKind_ = (c: Comp) => (isGlueSleeve_(c) ? "ТТК" : "ТУТ");
  /** Трубки, которые надеваются на кабель до обжима и пайки (владелец 15.10: «даже до обжимки она одевается, потому что с
   *  контактами неудобно; то же самое с оплёткой»; «термоусадки должны одеваться сразу на две стороны»): «Термоусадка поверх
   *  разъёма», «Термоусадка на место разделки» сторон, термоусадка на жгут и детали корпуса паяльных разъёмов. Резка — со
   *  своими отрезками; надевание — одна операция на обе стороны; усадка — у каждой стороны после её монтажа. */
  function sleeveItems_() {
    const conn: Array<{ ep: Endpoint; tag: string; comp: Comp; len: string }> = [];
    (["A", "B"] as Side[]).forEach((side) => endpointsOnSide_(side).forEach((ep) => {
      const sh = shrinkOf_(ep);
      if (sh) conn.push({ ep, tag: epName_(ep), ...sh });
    }));
    const jacket = jacketShrinkItems_();
    const harness = harnessSleeves_();
    // Разъём 2РМ / 2РМТ (G2): детали патрубка надевает сама карта пайки SDR_2RM (её шаг до пайки) — своей операции нет.
    // Правила 3: разъёмный кожух (две половины, закрываются вокруг распаянного разъёма) до пайки не надевают — только
    // «Сборка корпуса после пайки» (splitHood_).
    const housings = S.endpoints.filter(housingOn_).filter((ep) => !rm2Card_(ep)
      && !(groupRules_() && (housingPartsAt_(ep).length ? !slideOnParts_(ep).length : splitHood_(ep))));
    return { conn, jacket, harness, housings };
  }
  /** Резка трубок до обжима: рукава поверх разъёмов, трубки на место разделки, термоусадка на жгут. Отрезки одной трубки и
   *  длины — одной операцией; количество — на изделие (tutCount). */
  function sleeveCuts_(it: ReturnType<typeof sleeveItems_>): OpSpec[] {
    const cuts: OpSpec[] = [];
    const groups: Record<string, typeof it.conn> = {};
    it.conn.forEach((x) => { (groups[x.comp.id + "|" + x.len] || (groups[x.comp.id + "|" + x.len] = [])).push(x); });
    Object.keys(groups).forEach((k, i) => {
      const g = groups[k], c = g[0].comp;
      cuts.push({ type: "cutTut", opKey: "cutShr" + (i + 1), tmplHint: "CUT_TUT_short", cat: "Резка",
        label: `Резка ${tubeKind_(c)} поверх разъёма ${g.map((x) => x.tag).join(", ")} — ${g.length}×${g[0].len} мм`,
        tutArt: c.art || c.name || "", tutName: c.name || c.art || "", tutCount: g.length, tutSegs: [{ len: g[0].len, count: g.length }] });
    });
    const jg: Record<string, typeof it.jacket> = {};
    it.jacket.forEach((x) => { (jg[x.comp.id + "|" + x.len] || (jg[x.comp.id + "|" + x.len] = [])).push(x); });
    Object.keys(jg).forEach((k, i) => {
      const g = jg[k], c = g[0].comp, n = g.reduce((s, x) => s + x.count, 0);
      cuts.push({ type: "cutTut", opKey: "cutJs" + (i + 1), tmplHint: "CUT_TUT_short", cat: "Резка",
        label: `Резка ${tubeKind_(c)} на место разделки ${g.map((x) => endRu_(x.side)).join(", ")} — ${n}×${g[0].len} мм`,
        tutArt: c.art || c.name || "", tutName: c.name || c.art || "", tutCount: n, tutSegs: [{ len: g[0].len, count: n }] });
    });
    it.harness.forEach((s, i) => cuts.push({ type: "cutTut", opKey: "cutHs" + (i + 1), tmplHint: "CUT_TUT_short", cat: "Резка",
      label: `Резка ${s.comp.art || s.comp.name} — ${s.cnt}×${s.len || "?"} мм`,
      tutArt: s.comp.art || s.comp.name || "", tutName: s.comp.name || s.comp.art || "", tutCount: s.cnt, tutSegs: [{ len: s.len, count: s.cnt }] }));
    return cuts;
  }
  /** «Надеть трубки (стороны А и В)»: одна операция на изделие до первого обжима, разделки у разъёма или пайки. */
  function sleeveOn_(it: ReturnType<typeof sleeveItems_>): OpSpec | null {
    const parts: string[] = [];
    const byComp = <T extends { comp: Comp }>(list: T[]) => {
      const out = new Map<string, T[]>();
      list.forEach((x) => out.set(x.comp.id, [...(out.get(x.comp.id) || []), x]));
      return [...out.values()];
    };
    // «ТУТ 6/3мм», «ТТК 6/2»; артикул без вида трубки — с видом впереди.
    const tube = (c: Comp) => { const name = c.art || c.name || ""; return /^\s*(?:тут|ттк)/i.test(name) ? name : `${tubeKind_(c)} ${name}`; };
    byComp(it.jacket).forEach((g) => parts.push(`${tube(g[0].comp)} на место разделки ${g.map((x) => endRu_(x.side)).join(", ")} — ${g.reduce((s, x) => s + x.count, 0)} шт`));
    byComp(it.conn).forEach((g) => parts.push(`${tube(g[0].comp)} поверх разъёма ${g.map((x) => x.tag).join(", ")} — ${g.length} шт`));
    it.harness.forEach((s) => parts.push(`${s.comp.art || s.comp.name} ${allRjEndpoints_() ? "на кабель под хвостовики RJ" : "на жгут"} — ${s.cnt} шт`));
    const tubes = parts.length;
    // Правила 3 (G4): детали корпуса — своими артикулами из состава («кожух DS1045-50PA1 на X1»), не артикулом разъёма;
    // в сборку — что и на какой конец надето (рисунок листа: детали на кабеле, концы ещё не распаяны).
    const housingOn: Array<{ art: string; end: string; side: Side }> = [];
    it.housings.forEach((ep) => {
      const c = getCompById(ep.connId), own = groupRules_() ? slideOnParts_(ep).map((x) => x.art) : [];
      own.forEach((art) => housingOn.push({ art, end: epName_(ep), side: ep.side }));
      parts.push(own.length ? `${own.join(", ")} на ${epName_(ep)}` : `детали корпуса ${epName_(ep)}${c ? ` (${c.art || c.name})` : ""}`);
    });
    if (!parts.length) return null;
    const sides = (["A", "B"] as Side[]).filter((side) => endpointsOnSide_(side).length).map(endRu_);
    const where = sides.length === 2 ? ` (стороны ${bothRu_()})` : sides.length ? ` (сторона ${sides[0]})` : "";
    const pieces = it.jacket.reduce((s, x) => s + x.count, 0) + it.conn.length + it.harness.reduce((s, x) => s + x.cnt, 0);
    // Только детали корпуса (правила 3): норма карты INS_TUT — норма трубки, своей строки БД.ОП нет — «не задано» (noNorm).
    return { type: "insTut", opKey: "insSleeves", tmplHint: "INS_TUT", cat: "Монтаж", harness: true, tutCount: pieces,
      ...(housingOn.length ? { housingOn, ...(pieces ? {} : { noNorm: true }) } : {}),
      shrinkMaterials: tubeMaterials_([...it.jacket, ...it.conn, ...it.harness].map((item) => item.comp)),
      label: `${tubes ? "Надеть трубки" : "Надеть детали корпуса"}${where}: ${parts.join("; ")}` };
  }
  /** Стороны, которые обжимает автомат резки, когда до обжима надо надеть трубку или оплётку: станок обжимает конец при
   *  резке — надеть её раньше нельзя. Пусто — порядок честный. */
  function sleeveCrimpCutConflict_(): Side[] {
    // «Сложная сборка»: трубки и оплётку надевают после партий обжима при резке (порядок владельца 16.10, 713К.4 КБ1 —
    // мелкие терминалы проходят в трубку), предупреждать не о чем.
    if (isComplex_()) return [];
    const it = sleeveItems_();
    const any = it.conn.length || it.jacket.length || it.harness.length || braidOn_();
    return any ? crimpCutActiveSides_() : [];
  }
  /** Предупреждение формы: трубку надо надеть до обжима, а сторону обжимает станок при резке. */
  function sleeveWarning_(): string {
    const sides = sleeveCrimpCutConflict_();
    if (!sides.length) return "";
    return `Трубку надо надеть до обжима — обжим на станке для ${sides.length === 2 ? `сторон ${bothRu_()}` : `стороны ${endRu_(sides[0])}`} отключите или наденьте трубку до резки.`;
  }
  /** Усадка трубок у сторон: рукав поверх разъёма — после последней операции своего разъёма (монтаж, пайка, сборка
   *  корпуса), трубка на место разделки — после последней операции своей стороны. */
  function sleeveShrinks_(ops: OpSpec[], it: ReturnType<typeof sleeveItems_>) {
    it.conn.forEach((x) => {
      const side = x.ep.side, ord = endpointOrdinal_(x.ep);
      const own = (o: OpSpec) => o.epId === x.ep.id || ["stripCable", "shield", "idle"].some((k) => o.opKey === k + side + ord);
      let last = -1;
      ops.forEach((o, i) => { if (own(o)) last = i; });
      // Сторона — у усадки, как у усадки на месте разделки: без неё схема ПФ клала её в ПФ следующей стороны.
      ops.splice(last >= 0 ? last + 1 : ops.length, 0, { type: "heatTut", opKey: "heatShr" + side + ord, side, ord,
        tmplHint: isGlueSleeve_(x.comp) ? "HEAT_TTK_short" : "HEAT_TYT_short", cat: "Усадка", tutCount: 1, label: `Усадка ${tubeKind_(x.comp)} поверх разъёма ${x.tag}` });
    });
    const perSide: Partial<Record<Side, number>> = {};
    it.jacket.forEach((x) => {
      const mineSide = (o: OpSpec) => o.side === x.side && (!!o.epId || /^(stripCable|stripCores|shield|idle|heatShr|heatJs)/.test(o.opKey));
      let last = -1;
      ops.forEach((o, i) => { if (mineSide(o)) last = i; });
      const n = perSide[x.side] = (perSide[x.side] || 0) + 1;
      ops.splice(last >= 0 ? last + 1 : ops.length, 0, { type: "heatTut", opKey: "heatJs" + x.side + (n > 1 ? n : ""), side: x.side,
        tmplHint: isGlueSleeve_(x.comp) ? "HEAT_TTK_short" : "HEAT_TYT_short", cat: "Усадка", tutCount: x.count,
        label: `Усадка ${tubeKind_(x.comp)} на месте разделки ${endRu_(x.side)} — ${x.count} шт` });
    });
  }
  /** Кабель в оболочке (владелец 15.10: «на многожильном проводе обжим сначала с двух сторон а потом монтаж»): когда
   *  все кабели формы — многожильные в оболочке и руками обжимаются обе стороны, опрессовка всех разъёмов обеих сторон
   *  (с разделкой, скруткой экрана и изоляцией незадействованных жил своего конца) идёт до первого монтажа; монтаж А,
   *  потом В. Пайка — не обжим, стоит где стояла. Одиночные провода — как были: обжим А, монтаж А, обжим В, монтаж В
   *  (владелец 14.10). */
  function multicoreCrimpsFirst_(ops: OpSpec[]) {
    const wires = activeWires_();
    if (!wires.length || !wires.every((w) => isJacketedCable_(w) && wireCores_(w) > 1)) return;
    const crimps = ops.filter((o) => o.type === "prsTerm" && o.epId);
    if (!(["A", "B"] as Side[]).every((side) => crimps.some((o) => o.side === side))) return;
    const crimpEnds = new Set(crimps.map((o) => `${o.side}${o.ord}`));
    const prep = (o: OpSpec) => o.type === "prsTerm" || (!!o.side && crimpEnds.has(`${o.side}${o.ord}`) && /^(stripCable|stripCores|shield|idle)/.test(o.opKey));
    const firstMount = ops.findIndex((o) => !!o.epId && o.type !== "prsTerm");
    if (firstMount < 0) return;
    const late = ops.filter((o, i) => i > firstMount && prep(o));
    if (!late.length) return;
    const rest = ops.filter((o, i) => !(i > firstMount && prep(o)));
    rest.splice(firstMount, 0, ...late);
    ops.splice(0, ops.length, ...rest);
  }
  function autoOps(): OpSpec[] {
    if (S.tab === "coax") return getActiveOpsCoax_();
    const ops: OpSpec[] = [];
    const activeWires = activeWires_();
    let solderEnds = 0;
    const solderEndsBySide: Record<Side, number> = { A: 0, B: 0 };
    /** Разъёмы стороны, чьи ТУТ на чашках входят в счёт (без «ТУТ на каждый провод» — нет), — для названия усадки стороны. */
    const solderTagsBySide: Record<Side, Endpoint[]> = { A: [], B: [] };
    // ТУТ на чашки — трубкой каждого разъёма (b6, 17.12): выбранной технологом у разъёма или подобранной по Ø провода. Разъёмы
    // с одной трубкой — одной группой; одна группа на всё изделие (как до 17.12) даёт ту же резку, что и раньше.
    const tutGroups: Array<{ comp: Comp | null; ends: number; byLen: Record<string, number> }> = [];
    S.endpoints.forEach((e) => {
      if (e.method !== "solder" || e.tutOff) return;
      const routed = routedWireIdxs_(e);
      // ТУТ — на каждую жилу, что приходит на этот разъём (часть жил кабеля может идти на другой разъём стороны), и на
      // экран, припаянный к контакту.
      const replaced = topologyOn_() ? (S.topology?.tubes || []).filter((t) => {
        if (t.target.kind !== "cup") return false;
        const at = physicalAt_(t.target.end);
        return at.kind === "pin" && at.epId === e.id;
      }).map((t) => wireEndKey((t.target as { end: WireEnd }).end)) : [];
      const n0 = activeWires.filter((w) => routed.includes(w.idx)).reduce((s, w) => s + endUnits_(e, w) + shieldPinsAt_(e, w).length, 0) - new Set(replaced).size;
      // Правила 17.12 (1462): ТУТ — одна на чашку, поверх чашки и обоих проводов, а не на каждый провод: второй провод в той
      // же чашке своей трубки не получает. Прежние правила — по проводу, как было.
      const n = newRules_() ? n0 - [...cupWires_(e, new Set(replaced)).values()].reduce((sum, list) => sum + Math.max(0, list.length - 1), 0) : n0;
      if (!n) return;
      solderEnds += n;
      solderEndsBySide[e.side] += n;
      solderTagsBySide[e.side].push(e);
      const comp = solderTutOf_(e);
      let group = tutGroups.find((x) => x.comp === comp);
      if (!group) { group = { comp, ends: 0, byLen: {} }; tutGroups.push(group); }
      group.ends += n;
      const len = (e.tutLen || "").trim();
      group.byLen[len] = (group.byLen[len] || 0) + n;
    });
    tutGroups.forEach(({ comp: t, ends, byLen: tutByLen }) => {
      if (!tutByLen[""] || !(ends > 0)) return;
      // Тот же материал уходит и на рукава поверх разъёмов — на пайку остаётся то, что за вычетом их длины.
      const shrinkM = t ? S.endpoints.reduce((sum, e) => { const sh = shrinkOf_(e); return sh && sh.comp === t ? sum + (parseLengthVal_(sh.len) || 0) / 1000 : sum; }, 0)
        + jacketShrinkItems_().reduce((sum, js) => (js.comp === t ? sum + (parseLengthVal_(js.len) || 0) * js.count / 1000 : sum), 0) : 0;
      const placedM = topologyOn_() && t ? (S.topology?.tubes || []).reduce((sum, tube) => {
        const mat = topologyMaterial_(tube.material);
        return sum + (mat.art === (t.art || t.name) ? tube.lengthMm * tube.count / 1000 : 0);
      }, 0) : 0;
      const m = t ? Math.max(0, qtyNum(t) - shrinkM - placedM) : 0;
      if (m > 0) {
        const auto = String(Math.round(m * 1000 / ends));
        tutByLen[auto] = (tutByLen[auto] || 0) + tutByLen[""];
        delete tutByLen[""];
      }
    });
    const tutSegs = tutGroups.flatMap((g) => Object.keys(g.byLen).map((len) => ({ len, count: g.byLen[len] })));
    // ТУТ на чашки по трубкам: длины отрезков резки (для «ТУТ на чашки» у операции пайки, G2 — рисунок листа пайки).
    cupLens_ = new Map(tutGroups.map((g) => [g.comp?.id || "", Object.keys(g.byLen).filter(Boolean)]));
    // Разные трубки на чашках разных разъёмов — отрезки по трубкам (`tutParts`); одна трубка — как до 17.12, без них.
    const tutParts = tutGroups.length > 1 ? tutGroups.flatMap((g) => Object.keys(g.byLen).map((len) => ({
      art: g.comp ? g.comp.art || g.comp.name || "" : "", name: g.comp ? g.comp.name || g.comp.art || "" : "", count: g.byLen[len], len }))) : null;
    const crimpSides = crimpCutActiveSides_();
    const tinAtCut = crimpTinWireIdxs_(crimpSides.length === 1 ? crimpSides[0] : null);

    if (activeWires.length > 0) {
      const nameOf = (w: WireEntry) => { const c = getCompById(w.compId); return c ? (c.name || c.art) : "?"; };
      const cutLabel = (ws: WireEntry[], pfx: string) => { const ns = ws.map(nameOf); return ns.length === 1 ? `${pfx} — ${ns[0]}` : `${pfx} — ${ns.length} ${pluralRu(ns.length, "кабель", "кабеля", "кабелей")}`; };
      const splAtCut = spliceStripAtCut_();
      const splLen = spliceStripMm(S);
      const tinIdx = tinWireIndices_();
      // Кусок провода: его жилы, концы которых стоят на одних и тех же разъёмах сторон (провод ×2: одна жила — к «I3»,
      // другая — к «C»). Кабель в оболочке и провод без распиновки по разъёмам — целиком, по всем разъёмам стороны.
      // «Сложная сборка»: у куска ещё и то, что на концах без разъёма, — сросток или хвост (хвост «сросток → облуженный
      // конец» станок режет своей партией, CUT_WIRE+2strip+tin); `ks` — номера жил куска.
      type Join = "splice" | "tail" | null;
      type Piece = { w: WireEntry; units: number; ks: number[]; ends: Partial<Record<Side, Endpoint | null>> | null;
        joins?: Partial<Record<Side, Join>>; tail?: Side };
      const pieces: Piece[] = [];
      activeWires.forEach((w) => {
        if (wireCores_(w) > 1) { pieces.push({ w, units: unitCount_(w), ks: Array.from({ length: unitCount_(w) }, (_, k) => k), ends: null }); return; }
        const own = new Map<string, Piece>();
        for (let k = 0; k < unitCount_(w); k++) {
          const epA = unitEndpoint_(w, k, "A"), epB = unitEndpoint_(w, k, "B");
          const joins = isComplex_() ? { A: endJoined(S, w.idx, k, "A"), B: endJoined(S, w.idx, k, "B") } : undefined;
          const tail = joins ? (["A", "B"] as Side[]).find((side) => joins[side] === "tail" && tailAtCut_({ idx: w.idx, unit: k, side })) : undefined;
          const key = `${epA?.id ?? joins?.A ?? ""}|${epB?.id ?? joins?.B ?? ""}${tail ? `|T${tail}` : ""}`
            + (topologyOn_() ? `|${physicalOverride_({ idx: w.idx, unit: k, side: "A" })?.kind || ""}/${physicalOverride_({ idx: w.idx, unit: k, side: "B" })?.kind || ""}` : "");
          const piece = own.get(key);
          if (piece) { piece.units++; piece.ks.push(k); }
          else {
            const next: Piece = { w, units: 1, ks: [k], ends: { A: epA, B: epB }, ...(joins ? { joins } : {}), ...(tail ? { tail } : {}) };
            own.set(key, next); pieces.push(next);
          }
        }
      });
      const tailLen = tailStripMm(S);
      const stripOf = (w: WireEntry, piece: Piece) => {
        let a = "", b = "";
        // Обжимной конец, чью длину взяла резка, запоминается (stripEps_): его поле «Зачистка» видно и проверяется. Длина — под этот провод: у проводов разного сечения
        // она бывает разная, тогда у них и партии разные.
        const stripEps: StripTake[] = [], crimped = (e: Endpoint) => { stripEps.push({ ep: e, wires: [w] }); return epStripFor_(e, true, [w]); };
        // Коаксиал под пайку на роторе (G4): станок снимает оболочку, оплётку и диэлектрик одной программой.
        let ca: CoaxLayers_ | undefined, cb: CoaxLayers_ | undefined;
        const ends = piece.ends;
        if (splAtCut) (["A", "B"] as Side[]).forEach((side) => {
          const eps = endpointsOnSide_(side);
          if (topologyOn_()) {
            if (isJacketedCable_(w) || ends?.[side]) return;
          } else if (!eps.length || (ends ? !!ends[side] : eps.some((e) => routedWireIdxs_(e).includes(w.idx)))) return;
          // Хвост станок зачищает под лужение (2–3 мм), только когда сам его и лудит; иначе хвост при резке не трогают.
          const join = piece.joins?.[side];
          if (topologyOn_() && join !== "splice" && !(join === "tail" && piece.tail === side)) return;
          if (join === "tail" && piece.tail !== side) return;
          const len = join === "tail" ? tailLen : splLen;
          if (side === "A") a = len; else b = len;
        });
        const own = ends ? [ends.A, ends.B].filter((e): e is Endpoint => !!e) : S.endpoints.filter((e) => routedWireIdxs_(e).includes(w.idx));
        own.forEach((e) => {
          let len: string | null = null;
          if (epCrimpAtCut_(e)) len = crimped(e);
          // Ротор снимает только оболочку — «Разделка» строки «Кабели» (владелец 15.10: «жилы у многожильного не могут
          // разделываться на станке, они либо разделываются отдельно перед обжимом, либо на ОТП»): жилы зачищает своя
          // операция у разъёма (coreStripOp_). RJ — без зачистки жил (врезной контакт), складывание жилы — по своему
          // правилу ниже.
          else if (S.rotor && jacketedAt_(e, w) && (e.method === "solder" || (!isRjEndpoint_(e) && !(e.fold && isComplex_())))) {
            len = coaxSolder_(e, w) ? coaxJacketMm_(e, w) : epJacketMm_(e, w);
          }
          // «Без зачистки (ОТП)» — конец приходит на обжим уже зачищенным: его зачищает резка (владелец 14.10: «обжим с одной
          // и ОТП с другой» → «резка с обжимом А и зачисткой В»). Без ОТП конец под ручной обжим резка не трогает — его
          // зачищает пресс. Кабель в оболочке — по правилу ротора ниже.
          else if (e.method === "crimp" && e.otp && !jacketedAt_(e, w)) len = crimped(e);
          else if (e.method === "solder") len = solderStripMm_(e);
          else if (e.method === "crimp" && e.fold && isComplex_()) len = FOLD_STRIP_MM_;
          else if (e.method === "crimp" && isRjEndpoint_(e)) len = RJ_STRIP_MM_;
          // Без ротора кабель разделывают у разъёма («Разделка кабеля под обжим»), при резке его конец не трогают.
          else if (e.method === "crimp" && jacketedAt_(e, w)) len = S.rotor ? epJacketMm_(e, w) : null;
          else if (e.method === "crimp" && (e.double || epDoublePins_(e).length > 0)) len = crimped(e);
          if (len === null) return;
          const layers = S.rotor && coaxSolder_(e, w) ? coaxLayers_(e) : undefined;
          if (topologyOn_() && ends) {
            if (ends.A?.id === e.id) { a = len; ca = layers; }
            if (ends.B?.id === e.id) { b = len; cb = layers; }
          } else if (topologyOn_()) {
            const pins = physicalPinsAt_(e, w);
            if (pins.some((p) => p.end.side === "A")) { a = len; ca = layers; }
            if (pins.some((p) => p.end.side === "B")) { b = len; cb = layers; }
          } else if (e.side === "A") { a = len; ca = layers; } else { b = len; cb = layers; }
        });
        // Лужёный свободный конец зачищают под лужение: его длина главнее «Зачистки свободных концов» (тот блок — без
        // лужения); пустая длина свободной зачистки больше не прячет длину под лужение (719К.2 КБ1 «B ?», 04.10).
        const freeB = !topologyOn_() || piece.ks.every((unit) => implicitFreeB_(w, unit));
        const tinned = freeB && !endpointsOnSide_("B").length && S.tin.enabled && tinIdx.includes(activeWires.indexOf(w));
        const freeLen = S.freeStrip.enabled ? (S.freeStrip.len || "").trim() : "";
        if (!b && tinned) b = (S.tin.stripLen || "").trim() || freeLen || "—";
        if (freeB && !b && !endpointsOnSide_("B").length && S.freeStrip.enabled) b = freeLen || "—";
        return { a, b, stripEps, ...(ca ? { ca } : {}), ...(cb ? { cb } : {}) };
      };
      // Партии резки с обжимом (владелец 16.10, 713К.4 КБ1): концы, которые станок обжимает, — по терминалу каждой стороны
      // (SYM — одна партия, SHF — другая, T-DS1071 стороны В — своя; провод с терминалами на обоих концах — партия обжима
      // А и В). Конец в сростке или хвосте станок не обжимает. Партия обжимает концы на всех разъёмах своего терминала.
      const rotor = S.rotor;
      const termOf = (e: Endpoint | null) => (e ? e.termId : "");
      type Group = { pieces: Piece[]; a: string; b: string; stripEps: StripTake[]; crimpA: Endpoint[]; crimpB: Endpoint[]; tin: boolean; rot: boolean; tail: boolean; mark?: WireMarkRow;
        machine?: CoaxMachineKey; ca?: CoaxLayers_; cb?: CoaxLayers_ };
      const groups: Record<string, Group> = {};
      // Лазер ОБ.019 (владелец 20.11): у жил с разными надписями — своя партия резки (станок печатает одну пару надписей на
      // партию). Кабель в оболочке режется целиком — у его жил надписи разные, лазерной метки у него нет.
      const laserRows = laserOn_() ? new Map(wireMarkList_().rows.map((row) => [row.key, row])) : null;
      const markOf = (piece: Piece) => {
        if (!laserRows) return undefined;
        const rows = piece.ks.map((k) => laserRows.get(wireMarkKey(piece.w.idx, k)));
        const pair = (row: WireMarkRow | undefined) => laserPrintedKey(S.wireMarks, row);
        return rows.every((row) => !!row && pair(row) === pair(rows[0])) ? rows[0] : undefined;
      };
      const cutPieces = !laserRows ? pieces : pieces.flatMap((piece) => {
        if (!piece.ends || piece.ks.length < 2) return [piece];
        const byPair = new Map<string, number[]>();
        piece.ks.forEach((k) => { const row = laserRows.get(wireMarkKey(piece.w.idx, k)); const sig = laserPrintedKey(S.wireMarks, row); byPair.set(sig, [...(byPair.get(sig) || []), k]); });
        return byPair.size < 2 ? [piece] : [...byPair.values()].map((ks): Piece => ({ ...piece, units: ks.length, ks }));
      });
      cutPieces.forEach((piece) => {
        const w = piece.w;
        const s = stripOf(w, piece);
        const crimpA = piece.ends && epCrimpAtCut_(piece.ends.A) ? piece.ends.A! : null;
        const crimpB = piece.ends && epCrimpAtCut_(piece.ends.B) ? piece.ends.B! : null;
        const tin = (!!crimpA || !!crimpB) && tinAtCut.has(w.idx);
        const rot = rotor && isJacketedCable_(w);
        const tail = !!piece.tail && !crimpA && !crimpB;
        // Ротор: станок по наружному Ø кабеля из БД.ПРОВ (как у коаксиала) — только у резки с разделкой (без обжима и хвоста),
        // иначе станок в операцию не попадает и делить партию незачем; Ø неизвестен — без выбора, в ЭТК оба станка.
        const machine = rot && !crimpA && !crimpB && !tail && (s.a !== "" || s.b !== "")
          ? rotaryMachineByDia(cableRecOf_(getCompById(w.compId))?.od || 0) : "";
        // Резку с обжимом и хвосты режет BZW — лазера там нет, партии по надписям не делятся.
        const mark = !crimpA && !crimpB && !tail ? markOf(piece) : undefined;
        const sig = `${s.a}|${s.b}|${crimpA ? "A" : ""}${crimpB ? "B" : ""}${tin ? "T" : ""}|${termOf(crimpA)}/${termOf(crimpB)}|${rot ? "R" : ""}${tail ? "|L" : ""}`
          + (mark ? `|M${laserPrintedKey(S.wireMarks, mark)}` : "") + (machine ? `|S${machine}` : "")
          + (s.ca || s.cb ? `|C${s.ca ? `${s.ca.braid}/${s.ca.core}` : ""}|${s.cb ? `${s.cb.braid}/${s.cb.core}` : ""}` : "");
        const g = groups[sig] || (groups[sig] = { pieces: [], a: s.a, b: s.b, stripEps: [], crimpA: [], crimpB: [], tin, rot, tail, ...(mark ? { mark } : {}),
          ...(machine ? { machine } : {}), ...(s.ca ? { ca: s.ca } : {}), ...(s.cb ? { cb: s.cb } : {}) });
        g.pieces.push(piece); g.stripEps.push(...s.stripEps);
        if (crimpA && !g.crimpA.includes(crimpA)) g.crimpA.push(crimpA);
        if (crimpB && !g.crimpB.includes(crimpB)) g.crimpB.push(crimpB);
      });
      let ci = 0;
      Object.keys(groups).forEach((sig) => {
        const g = groups[sig];
        const ws = [...new Set(g.pieces.map((p) => p.w))];
        const units: Record<number, number> = {};
        g.pieces.forEach((p) => { units[p.w.idx] = (units[p.w.idx] || 0) + p.units; });
        const part = Object.fromEntries(ws.filter((w) => units[w.idx] < unitCount_(w)).map((w) => [w.idx, units[w.idx]]));
        const own = { wireIdxs: ws.map((w) => w.idx), ...(Object.keys(part).length ? { wireUnits: part } : {}),
          ...(isComplex_() ? { cutUnits: g.pieces.flatMap((p) => p.ks.map((k): [number, number] => [p.w.idx, k])) } : {}) };
        const hasA = g.a !== "", hasB = g.b !== "", n = (hasA ? 1 : 0) + (hasB ? 1 : 0);
        const key = ci === 0 ? "cutWire" : "cutWire" + ci; ci++;
        stripEps_.set(key, g.stripEps);
        const dashless = (s: string) => (s === "—" ? "" : s);
        // Коаксиал (G4): кроме оболочки — оплётка и диэлектрик стороны (`braidA`, `coreA`), «—» — не задано.
        const strip = { a: hasA, lenA: dashless(g.a), b: hasB, lenB: dashless(g.b),
          ...(g.ca ? { braidA: dashless(g.ca.braid), coreA: dashless(g.ca.core) } : {}), ...(g.cb ? { braidB: dashless(g.cb.braid), coreB: dashless(g.cb.core) } : {}) };
        const laser = g.mark ? { laserMark: laserMarkOf(S.wireMarks, g.mark.textA, g.mark.textB) } : {};
        const artOf = (ep: Endpoint) => { const t = getCompById(ep.termId)!; return t.art || t.name; };
        const many = (list: Endpoint[]) => (list.length > 1 ? list.map((e) => e.id) : undefined);
        if (g.crimpA.length && g.crimpB.length) {
          // Обе стороны на станке с двумя аппликаторами: ручной опрессовки у этих концов нет. Терминалы сторон могут
          // различаться — в названии оба. Карты CUT_WIRE+2crimp нет в библиотеке — норма и карта односторонней резки.
          const epA = g.crimpA[0], epB = g.crimpB[0];
          const terms = artOf(epA) === artOf(epB) ? artOf(epA) : `${artOf(epA)} / ${artOf(epB)}`;
          ops.push({ type: "cutWireCrimp", opKey: key, side: "A", crimpEpId: epA.id, crimpEpIdB: epB.id, crimpEpIds: many(g.crimpA), crimpEpIdsB: many(g.crimpB),
            crimpTerms: terms, label: cutLabel(ws, `Резка с обжимом ${bothRu_()} (${terms})`),
            ...own, tmplHint: hasTemplateCode_(CRIMP_BOTH_CODE_) ? CRIMP_BOTH_CODE_ : "CUT_WIRE+1crimp", tmplWant: CRIMP_BOTH_CODE_, strip });
        } else if (g.crimpA.length || g.crimpB.length) {
          const crimpSide: Side = g.crimpA.length ? "A" : "B", list = g.crimpA.length ? g.crimpA : g.crimpB, crimpEp = list[0];
          const term = artOf(crimpEp);
          // С лужением свободного конца тем же станком (BZW-5.0+Z) отдельной операции «Лужение» у этих проводов нет.
          ops.push({ type: "cutWireCrimp", opKey: key, side: crimpSide, crimpEpId: crimpEp.id, crimpEpIds: many(list), crimpTerms: term,
            label: cutLabel(ws, `Резка с обжимом ${endRu_(crimpSide)} (${term})${g.tin ? " и лужением" : (crimpSide === "A" ? hasB : hasA) ? ` и зачисткой ${endRu_(crimpSide === "A" ? "B" : "A")}` : ""}`),
            ...own, tmplHint: g.tin ? CRIMP_TIN_CODE_ : "CUT_WIRE+1crimp", strip, ...(g.tin ? { tin: true } : {}) });
        } else if (g.tail) {
          // Хвосты «сросток → облуженный конец» (владелец 16.10): резка, зачистка конца под сросток и хвоста, лужение хвоста —
          // одной операцией на BZW-5.0+Z, без отдельных «Зачистки хвостов» и «Лужения хвостов».
          ops.push({ type: "cutWireStrip", opKey: key, label: cutLabel(ws, "Резка с зачисткой двух концов и лужением"), ...own,
            tmplHint: TAIL_CUT_CODE_, cat: "Резка", strip, tin: true });
        } else if (n === 0) {
          ops.push({ type: "cutWire", opKey: key, label: cutLabel(ws, "Резка"), ...own, tmplHint: "CUT_WIRE_auto", cat: "Резка", ...laser });
        } else {
          // Ротор — только оболочка: её длина в названии (жилы зачищает своя операция у разъёма).
          const sizes = !g.rot ? "" : g.ca || g.cb ? `: ${coaxLayersText_({ a: g.a, b: g.b }, { a: g.ca?.braid || "", b: g.cb?.braid || "" }, { a: g.ca?.core || "", b: g.cb?.core || "" }, endRu_("B"))}`
            : `: ${jacketCoreText_({ a: g.a, b: g.b }, { a: "", b: "" }, endRu_("B"))}`;
          // Многожильный кабель на роторе (713К.4, 10.12): своя карта «Резка с разделкой многожильного кабеля»
          // (CUT_CABLE+Nstrip); пока её нет в библиотеке — коаксиальная карта ротора с пометкой «вместо … — нет карты».
          const cableCard = g.rot && ws.some((w) => wireCores_(w) > 1) ? `CUT_CABLE+${n}strip` : "";
          ops.push({ type: "cutWireStrip", opKey: key, label: cutLabel(ws, `Резка с разделкой${g.rot ? " на роторе" : ""} (${n} ст.${sizes})`),
            ...own, tmplHint: cableCard && hasTemplateCode_(cableCard) ? cableCard : `${g.rot ? "CUT_COAX" : "CUT_WIRE"}+${n}strip`,
            ...(cableCard ? { tmplWant: cableCard } : {}), strip, ...laser,
            ...(g.rot && g.machine ? { machine: COAX_MACHINES[g.machine].model } : {}) });
        }
      });
      if (solderEnds > 0 && (tutGroups.some((g) => g.comp) || tutSegs.some((s) => s.len))) {
        const tut = tutGroups[0]?.comp ?? null;
        const segLbl = tutSegs.map((s) => (s.len ? `${s.count}×${s.len}мм` : `${s.count} шт`)).join(" + ");
        ops.push({ type: "cutTut", opKey: "cutTut", label: `Резка ТУТ — ${segLbl} (на пайку)`, tmplHint: "CUT_TUT_short", cat: "Резка",
          tutArt: tut ? (tut.art || tut.name || "") : "", tutName: tut ? (tut.name || tut.art || "") : "", tutCount: solderEnds, tutSegs, ...(tutParts ? { tutParts } : {}) });
        ops.push({ type: "insTut", opKey: "insTut", label: `Надеть ТУТ на провод — ${solderEnds} шт`, tmplHint: "INS_TUT", cat: "Монтаж", tutCount: solderEnds });
      }
    }

    let firstTermSeen = false;
    const solderStrips = new Set<string>();
    const sideEnds = { A: cableEnds_("A"), B: cableEnds_("B") };
    (["A", "B"] as Side[]).forEach((side) => endpointsOnSide_(side).forEach((ep) => {
      const ord = endpointOrdinal_(ep);
      const conn = ep.connId ? getCompById(ep.connId) : null;
      const term = ep.termId ? getCompById(ep.termId) : null;
      const tag = epName_(ep);
      // Конец кабеля в оболочке: разделка, экран и незадействованные жилы — один раз на сторону, у первого разъёма,
      // куда идут его жилы (жилы 1–10 → В1, 11–19 → В2 — оболочку снимают один раз).
      const mine = sideEnds[side].filter((x) => x.eps[0] === ep);
      const tags = [...new Set(mine.flatMap((x) => x.eps.map(epName_)))].join(", ") || tag;
      const count = (list: typeof mine) => list.reduce((s, x) => s + Math.max(1, Math.round(Number(x.w.qty) || 1)), 0);
      const cableOps = (how: string) => {
        const out: OpSpec[] = [];
        if (mine.length && !S.rotor && (conn || ep.method === "crimp")) {
          // Разделка у разъёма — оболочка и зачистка жил под обжим или пайку (владелец 15.10: «жилы у многожильного не
          // могут разделываться на станке, они либо разделываются отдельно перед обжимом, либо на ОТП»): с «Без зачистки
          // (ОТП)» жилы зачищает ОТП при обжиме — здесь только оболочка; у RJ жилы не зачищают — врезной контакт.
          // Коаксиал под пайку (G4): оболочка, оплётка и диэлектрик — размеры разъёма, без умолчаний; прочие кабели того же
          // разъёма — своей операцией по прежним правилам (ревью #1499: смешанный разъём не даёт коаксиалу чужих 20 мм).
          const coaxMine = mine.filter((x) => coaxSolder_(ep, x.w)), plain = mine.filter((x) => !coaxSolder_(ep, x.w));
          const key = side === "A" ? "a" : "b";
          const dash = (v: string) => (v === "—" ? "" : v);
          if (plain.length) {
            const jacket = epJacketMm_(ep, plain[0].w), crimped = ep.method !== "solder" && !isRjEndpoint_(ep) && !ep.otp;
            const card = { type: "stripCable", opKey: "stripCable" + side + ord, side, ord,
              tmplHint: stripCableTmpl_(getCompById(plain[0].w.compId), plain.some((x) => x.screened)), cat: "Разделка" }, wires = plain.map((x) => x.w);
            const core = crimped ? epStripFor_(ep, stripsByMachine_(card), wires) : ep.method === "solder" && !isRjEndpoint_(ep) ? solderStripMm_(ep) : "";
            const title = (mm: string) => `Разделка кабеля ${how} ${tags} (${jacketCoreText_({ a: jacket, b: "" }, { a: mm, b: "" })}) — ${count(plain)} конц.`;
            const { tmplHint, cat, ...head } = card, label = title(core), was = title(crimped ? epStripLen_(ep, wires) : core);
            if (crimped) stripEps_.set(card.opKey, [{ ep, wires }]);
            out.push({ ...head, label, tmplHint, cat, tutCount: count(plain), ...(was === label ? {} : { was: { label: was } }),
              strip: { a: key === "a", lenA: key === "a" ? jacket : "", b: key === "b", lenB: key === "b" ? jacket : "",
                ...(core ? { [key === "a" ? "coreA" : "coreB"]: core === "—" ? "" : core } : {}) } });
          }
          if (coaxMine.length) {
            const coax = coaxLayers_(ep), jacket = coaxJacketMm_(ep, coaxMine[0].w);
            const sizes = coaxLayersText_({ a: jacket, b: "" }, { a: coax.braid, b: "" }, { a: coax.core, b: "" });
            out.push({ type: "stripCable", opKey: (plain.length ? "stripCoax" : "stripCable") + side + ord, side, ord,
              label: `Разделка коаксиала ${how} ${tags} (${sizes}) — ${count(coaxMine)} конц.`,
              tmplHint: hasTemplateCode_("STRIP_COAX_auto") ? "STRIP_COAX_auto" : stripCableTmpl_(getCompById(coaxMine[0].w.compId), true), cat: "Разделка", tutCount: count(coaxMine),
              strip: { a: key === "a", lenA: key === "a" ? dash(jacket) : "", b: key === "b", lenB: key === "b" ? dash(jacket) : "",
                [key === "a" ? "coreA" : "coreB"]: dash(coax.core), [key === "a" ? "braidA" : "braidB"]: dash(coax.braid) } });
          }
        }
        const shielded = mine.filter((x) => x.screened);
        const bundle = shielded.length ? shieldBundle_(ep) : null;
        if (bundle) {
          // Оплётки на контакты по чертежу (G4): все экраны стороны — поровну на контакты списка; способ —
          // по чертежу, «не задано» держит выпуск ЭТК (сборщик: `shieldBundle` у пайки разъёма).
          const total = count(shielded), list = bundle.contacts.join(", "), words = SHIELD_METHOD_TEXT_[bundle.method];
          const label = bundle.method === "twist" ? `Скрутка оплёток в вывод на контакты ${tags}: ${list} — ${total} шт`
            : `Оплётки на контакты ${tags}: ${list} (${bundle.method ? words : "способ не задан"}) — ${total} шт`;
          out.push({ type: "stripCable", opKey: "shield" + side + ord, side, ord, cat: "Разделка", tutCount: total,
            tmplHint: hasTemplateCode_(SHIELD_CODE_) ? SHIELD_CODE_ : "STRIP_CABLE_sheld", tmplWant: SHIELD_CODE_, label,
            shieldNote: `на контакты ${list} (${shieldShare_(total, bundle.contacts.length)} на контакт): ${words}` });
        } else if (shielded.length) {
          // Экран, заведённый на контакт, скручивают в вывод под контакт; остальные — скручивают и изолируют.
          const total = count(shielded);
          const onPin = Math.min(total, shielded.reduce((s, x) => s + x.shieldPins.length, 0));
          const where = [...new Set(shielded.flatMap((x) => x.shieldPins.map((p) => `${endName_(p.ep)}·${p.pin}`)))].join(", ");
          // Без контакта: «на корпус» (WireEntry.shieldTo) — вывод на корпус, иначе изолировать.
          const free = total - onPin;
          const toCase = Math.min(free, count(shielded.filter((x) => x.w.shieldTo === "case" && !x.shieldPins.length)));
          const rest = [onPin ? `на контакт ${where} — ${onPin}` : "", toCase ? `на корпус — ${toCase}` : "", free - toCase ? `изолировать — ${free - toCase}` : ""].filter(Boolean);
          const label = toCase === total ? `Скрутка экрана в вывод на корпус ${tags} — ${total} шт`
            : !onPin && !toCase ? `Скрутка и изоляция экрана ${tags} — ${total} шт`
              : onPin === total ? `Скрутка экрана в вывод на контакт ${where} — ${total} шт`
                : `Скрутка экрана ${tags} — ${total} шт: ${rest.join(", ")}`;
          // Карты «Скрутка экрана» (БД.ОП TWST_SHILED) в библиотеке может не быть — тогда разделка экранированного кабеля.
          // Куда экран — в ЭТК строкой «Экран» в параметрах операции (fields.shield.note): карта операции общая.
          const shieldNote = toCase === total ? "скрутить в вывод, на корпус" : !onPin && !toCase ? "скрутить и изолировать"
            : onPin === total ? `скрутить в вывод, на контакт ${where}` : rest.join(", ");
          out.push({ type: "stripCable", opKey: "shield" + side + ord, side, ord, cat: "Разделка", tutCount: total,
            tmplHint: hasTemplateCode_(SHIELD_CODE_) ? SHIELD_CODE_ : "STRIP_CABLE_sheld", tmplWant: SHIELD_CODE_, label, shieldNote });
        }
        const idle = mine.reduce((s, x) => s + x.unused.length, 0);
        if (idle) {
          out.push({ type: "endCap", opKey: "idle" + side + ord, side, ord, tmplHint: "INS_END_CAP", cat: "Подготовка", tutCount: idle,
            label: `Обрезка и изоляция незадействованных жил ${tags} — ${idle} шт` });
        }
        const cores = coreStrip(how);
        if (cores) out.push(cores);
        return out;
      };
      /** Зачистка жил кабеля в оболочке после ротора (владелец 15.10: «жилы у многожильного не могут разделываться на
       *  станке, они либо разделываются отдельно перед обжимом, либо на ОТП»): своя операция у каждого разъёма, перед
       *  обжимом или пайкой, карта STRIP_WIRE (та же, что у зачистки концов под сростки). Нет — «Без зачистки (ОТП)» (жилы
       *  зачищает ОТП при обжиме), обжим на станке резки, RJ (врезной контакт), сложенная жила (своя зачистка при резке). */
      const coreStrip = (how: string): OpSpec | null => {
        if (!S.rotor) return null;
        const crimped = ep.method !== "solder";
        if (crimped ? !term || ep.otp || epCrimpAtCut_(ep) || isRjEndpoint_(ep) || (ep.fold && isComplex_()) : !conn) return null;
        const routed = routedWireIdxs_(ep);
        // Коаксиал под пайку (G4): диэлектрик снимает разделка (ротор или «Разделка коаксиала»), своей зачистки жил нет.
        const wires = activeWires_().filter((w) => coresApart_(w) && routed.includes(w.idx)), n = wires.reduce((s, w) => s + endUnits_(ep, w), 0);
        if (!n) return null;
        const card = coreStripCard_(ep), len = crimped ? epStripFor_(ep, stripsByMachine_(card), wires) : solderStripMm_(ep);
        const mm = len === "—" ? "" : len, key = side === "A" ? "a" : "b";
        const title = (text: string) => `Зачистка жил ${how} ${tag} (${text && text !== "—" ? text.replace(".", ",") : "?"} мм) — ${n} шт`, label = title(mm), was = title(crimped ? epStripLen_(ep, wires) : solderStripWas_(ep));
        if (crimped) stripEps_.set(card.opKey, [{ ep, wires }]);
        return { type: card.type, opKey: card.opKey, side, ord, tmplHint: card.tmplHint, cat: card.cat, tutCount: n, label,
          strip: { a: key === "a", lenA: key === "a" ? mm : "", b: key === "b", lenB: key === "b" ? mm : "" }, ...(was === label ? {} : { was: { label: was } }) };
      };
      if (ep.method === "solder") {
        if (!conn) return;
        const own = cableOps("под пайку");
        own.forEach((o) => { if (/^strip(Cable|Cores|Coax)/.test(o.opKey)) solderStrips.add(o.opKey); });
        ops.push(...own);
        ops.push({ type: "solderConn", opKey: endpointOpKey_(side, ord, "solder"), side, ord, epId: ep.id,
          label: `Пайка ${isLugConn_(conn) ? "наконечника" : "разъёма"} ${tag} — ${conn.art || conn.name}`, tmplHint: solderCard_(ep) || undefined });
      } else {
        const prep = cableOps("под обжим");
        ops.push(...prep);
        // Правила 6: провод, зачищенный до обжима (резкой или своей зачисткой жил), — станок без зачистки (PRS_TERMINAL_press),
        // остальные — ОТП с зачисткой (PRS_TERMINAL_auto). Карты нет в библиотеке — подбор, как раньше.
        const preStripped = prep.some((o) => /^stripCores/.test(o.opKey) || (o.type === "stripCable" && !!(o.strip?.coreA || o.strip?.coreB)))
          || cutStripsEnd_(ep);
        const prsCard = !opsRules_() ? "" : preStripped && hasOperation_(PRS_PRESS_CODE_) ? PRS_PRESS_CODE_ : hasTemplateCode_(PRS_AUTO_CODE_) ? PRS_AUTO_CODE_ : "";
        const insCard = opsRules_() && term ? terminalCard_(term.art || term.name || "") : "";
        // Терминалы, которые обжал станок при резке (своей партией), второй раз вручную не обжимаются.
        if (term && !epCrimpAtCut_(ep)) {
          ops.push({ type: "prsTerm", opKey: endpointOpKey_(side, ord, "prs"), side, ord, epId: ep.id,
            label: `Опрессовка ${LUG_RE_.test(term.art || term.name || "") ? "наконечников" : "терминалов"} ${tag}`
              + (ep.double ? ` (${epPer_(ep) > 2 ? "по " + epPer_(ep) + " провода" : "двойной обжим"})` : epDoublePins_(ep).length ? ` (двойной обжим: конт. ${epDoublePins_(ep).join(", ")})` : "")
              + (ep.fold && isComplex_() ? " (жила сложена)" : ""),
            cat: `Опрессовка терминалов (${endRu_(side)})`, tmplHint: lugTmplHint_(term.art || term.name) || prsCard || undefined,
            termArt: term.art || term.name || "", firstTerm: !firstTermSeen });
          firstTermSeen = true;
        }
        if (conn && isRjConn_(conn)) {
          const cat = rjCableCat_();
          ops.push({ type: "insTerm", opKey: endpointOpKey_(side, ord, "ins"), side, ord, epId: ep.id,
            label: `Монтаж RJ ${tag} — ${conn.art || conn.name}`, tmplHint: cat === "cat5" ? "INS_RJ_cat5" : "INS_RJ_cat6/7", termArt: "" });
        } else if (conn) {
          ops.push({ type: "insTerm", opKey: endpointOpKey_(side, ord, "ins"), side, ord, epId: ep.id,
            label: `Монтаж в разъём ${tag} — ${conn.art || conn.name}`, cat: `Монтаж терминалов (${endRu_(side)})`,
            ...(insCard ? { tmplHint: insCard } : {}), termArt: term ? (term.art || term.name || "") : "" });
        }
      }
    }));
    multicoreCrimpsFirst_(ops);

    // ТУТ «на пайку» надевается прямо перед пайкой — после обжима и монтажа другой стороны, с той стороны, где паяют
    // (владелец 12.10.2026: «обычно сначала обжим, вставляем, потом одеть трубки и паять»). Режется она по-прежнему с проводами.
    const insTutAt = ops.findIndex((o) => o.opKey === "insTut");
    const solderAt = ops.findIndex((o) => solderStrips.has(o.opKey) || o.type === "solderConn");
    if (insTutAt >= 0 && solderAt > insTutAt) {
      const [insTut] = ops.splice(insTutAt, 1);
      ops.splice(solderAt - 1, 0, insTut);
    }

    // Правила 3: корпус стороны А собирают после пайки стороны В — тогда ПФ «Сторона А собрана» кончался бы после работ
    // стороны В. Усадка ТУТ — у каждой стороны сразу после её пайки, корпус стороны — сразу за ней.
    // Только «Межплатная»: в «Сложной сборке» ПФ строит своя схема (complexGraph_) по ветвям, усадка — общая, как раньше.
    const sideHeat = groupRules_() && S.tab === "inter" && ops.some((o) => o.opKey === "insTut") && solderEndsBySide.A > 0 && solderEndsBySide.B > 0
      && S.endpoints.some((ep) => ep.side === "A" && housingOn_(ep) && splitHood_(ep));
    if (sideHeat) {
      (["A", "B"] as Side[]).forEach((side) => {
        const tags = solderTagsBySide[side].map(epName_).join(", ");
        const heat: OpSpec = { type: "heatTut", opKey: "heatTut" + side, side, label: `Усадка ТУТ ${tags} — ${solderEndsBySide[side]} шт`,
          tmplHint: "HEAT_TYT_short", cat: "Усадка", tutCount: solderEndsBySide[side] };
        let last = -1;
        ops.forEach((o, i) => { if (o.type === "solderConn" && o.side === side) last = i; });
        ops.splice(last >= 0 ? last + 1 : ops.length, 0, heat);
      });
    } else if (ops.some((o) => o.opKey === "insTut")) {
      ops.push({ type: "heatTut", opKey: "heatTut", label: `Усадка ТУТ — ${solderEnds} шт`, tmplHint: "HEAT_TYT_short", cat: "Усадка", tutCount: solderEnds });
    }
    // «Сборка корпуса после пайки» (владелец 15.10): пайка → усадка ТУТ на чашках → сборка корпуса (кожух, винты, зажим
    // кабеля) → усадка наружных трубок стороны. Детали корпуса надеваются на кабель до пайки — в «Надеть трубки».
    let housingAt = ops.findIndex((o) => o.opKey === "heatTut");
    const sideHeatAt = (side: Side) => { let at = -1; ops.forEach((o, i) => { if (o.opKey === "heatTut" + side || (o.type === "insHousing" && o.side === side)) at = i; }); return at; };
    S.endpoints.filter(housingOn_).forEach((ep) => {
      const side = ep.side, ord = endpointOrdinal_(ep), conn = getCompById(ep.connId), tmpl = housingTmpl_(ep);
      // Детали корпуса из состава (G2): кожух — в «Монтаж корпуса»; уплотнение входа скрученной трубкой — своей операцией
      // INS_SEAL_TUBE до монтажа патрубка (зажим патрубка ложится на уплотнение). Деталь — на один корпус.
      const parts = housingPartsAt_(ep).filter((p) => !!p.comp).map((p) => ({ ...p, row: housingPartRow_(p.comp!, housingHolders_(p.art)) }));
      const own = parts.filter((p) => p.role === "housing").map((p) => p.row), seals = parts.filter((p) => p.role === "seal").map((p) => p.row);
      const word = tmpl === HOUSING_2RM_CODE_ ? "Монтаж патрубка" : "Сборка корпуса после пайки";
      // Правила 3: разъёмный кожух и оплётки на контактах — сборщик правит строки карты о деталях «до пайки» и экране.
      const split = groupRules_() && splitHood_(ep), braids = shieldBundle_(ep);
      const op: OpSpec = { type: "insHousing", opKey: "housing" + side + ord, side, ord, epId: ep.id, units: 1,
        ...(split ? { hoodSplit: true } : {}), ...(braids && braids.braids > 0 ? { braidContacts: braids.contacts.join(", ") } : {}),
        ...(split && sheetRules_() && routedWireIdxs_(ep).every((idx) => { const w = activeWires_().find((x) => x.idx === idx); return !!w && wireCores_(w) <= 1 && !isCoaxWire_(w) && shieldCount_(w) === 0; }) ? { hoodPlain: true as const } : {}),
        ...(tmpl ? { tmplHint: tmpl, cat: "Монтаж корпуса" } : {}), ...(own.length ? { housingParts: own } : {}),
        label: `${word} ${epName_(ep)}${conn ? ` — ${conn.art || conn.name}` : ""}${own.length ? `, ${own.map((p) => p.art).join(", ")}` : ""}${tmpl || (groupRules_() && S.selectedTemplates["housing" + side + ord]) ? "" : " (норма — уточнить)"}` };
      const seal: OpSpec | null = seals.length ? { type: "insHousing", opKey: "sealTube" + side + ord, side, ord, epId: ep.id, units: 1,
        tmplHint: SEAL_TUBE_CODE_, cat: "Монтаж", housingParts: seals,
        label: `Уплотнение входа ${epName_(ep)} скрученной трубкой — ${seals.map((p) => p.art).join(", ")}` } : null;
      const pair = seal ? [seal, op] : [op];
      if (sideHeat && sideHeatAt(side) >= 0) { ops.splice(sideHeatAt(side) + 1, 0, ...pair); return; }
      if (housingAt >= 0) { ops.splice(housingAt + 1, 0, ...pair); housingAt += pair.length; return; }
      const solder = ops.findIndex((o) => o.type === "solderConn" && o.epId === ep.id);
      ops.splice(solder >= 0 ? solder + 1 : ops.length, 0, ...pair);
    });
    const sleeves = sleeveItems_();
    sleeveShrinks_(ops, sleeves);
    const seal = sealOp_();
    if (seal) { const h = ops.findIndex((o) => o.type === "insHousing"); ops.splice(h >= 0 ? h : ops.length, 0, seal); }
    if (S.twist.enabled && getTwistSelectionCount() > 0) {
      const twistOp: OpSpec = { type: "twist", opKey: "twist", label: "Свивка", cat: "Свивка" };
      // Сторона А собрана, потом свивка, потом сторона В. «Свивка после опресовки» (владелец 15.10): свивают обжатые
      // провода — опрессовка В идёт до свивки, монтаж В (разъём, пайка) — после неё. Опрессовки В, что стояли после
      // первого монтажа В (В2 после В1), уходят к ней вместе с разделкой своего конца.
      const firstB = ops.findIndex((o) => o.side === "B" && o.epId);
      const mountB = ops.findIndex((o, i) => i >= firstB && o.side === "B" && o.epId && o.type !== "prsTerm");
      if (firstB < 0) ops.push(twistOp);
      else if (mountB < 0) {
        // У стороны В только обжим (терминалы без колодки) — свивка сразу после последней опрессовки.
        const lastPrs = ops.reduce((last, o, i) => (o.type === "prsTerm" ? i : last), -1);
        ops.splice(Math.max(firstB, lastPrs + 1), 0, twistOp);
      } else {
        const lateCrimps = new Set(ops.filter((o, i) => i > mountB && o.side === "B" && o.type === "prsTerm").map((o) => o.ord));
        const late = (o: OpSpec, i: number) => i > mountB && o.side === "B" && lateCrimps.has(o.ord) && !solderStrips.has(o.opKey)
          && (o.type === "prsTerm" || o.type === "stripCable" || o.type === "endCap");
        const moved = ops.filter(late);
        const rest = ops.filter((o, i) => !late(o, i));
        rest.splice(mountB, 0, ...moved, twistOp);
        ops.splice(0, ops.length, ...rest);
      }
    }
    const tinOn = endpointsOnSide_("B").length === 0 && S.tin.enabled;
    const tinLeft = tinWireIndices_().map((i) => activeWires[i].idx).filter((idx) => !tinAtCut.has(idx));
    // Хвосты под лужение: без стороны В вместе с «Лужением свободных концов» — одна операция, иначе своя после резки.
    const tailTin = tailTinEnds_();
    if (tinOn && tinLeft.length > 0) {
      if (topologyOn_()) {
        const ends = [...activeWires.filter((w) => tinLeft.includes(w.idx)).flatMap((w) => Array.from({ length: unitCount_(w) }, (_, unit) => unit)
          .filter((unit) => implicitFreeB_(w, unit)).map((unit): WireEnd => ({ idx: w.idx, unit, side: "B" }))), ...tailTin];
        const counts: Record<number, number> = {};
        ends.forEach((e) => { counts[e.idx] = (counts[e.idx] || 0) + 1; });
        ops.push({ type: "tin", opKey: "tin", label: "Лужение свободных концов", cat: "Лужение", tmplHint: "SDR_tin",
          wireIdxs: Object.keys(counts).map(Number), wireUnits: counts, units: ends.length, physicalEnds: ends });
      } else if (!tailTin.length) ops.push({ type: "tin", opKey: "tin", label: "Лужение", cat: "Лужение", ...(tinAtCut.size ? { wireIdxs: tinLeft } : {}) });
      else {
        const units = activeWires.filter((w) => tinLeft.includes(w.idx)).reduce((n, w) => n + unitCount_(w), 0) + tailTin.length;
        ops.push({ type: "tin", opKey: "tin", label: `Лужение свободных концов и хвостов — ${units} конц.`, cat: "Лужение",
          wireIdxs: [...new Set([...tinLeft, ...tailTin.map((e) => e.idx)])], units });
      }
    }
    const tailPrep = [tailStripOp_(), !(tinOn && tinLeft.length > 0) && tailTin.length ? tailTinOp_(tailTin) : null].filter((o): o is OpSpec => !!o)
      .concat(tailLugOps_());

    const dress: OpSpec[] = [];
    // Термоусадка на жгут режется и надевается вместе с прочими трубками до обжима (sleeveCuts_/sleeveOn_), здесь — усадка.
    const hsCount = sleeves.harness.reduce((n, s) => n + s.cnt, 0);
    if (hsCount) {
      dress.push({ type: "heatTut", opKey: "heatHs", tmplHint: "HEAT_TTK_short", cat: "Усадка", tutCount: hsCount, harness: true, label: `Усадка термоусадки на жгуте — ${hsCount} шт` });
    }
    const allKdMarks = S.mark ? markSpecs(S.markRows || [], comps()) : [];
    // «Сложная сборка»: метки-трубки из состава — свои резка, надевание и усадка (markTubeOps_), в «Маркировку» не идут.
    // Метки на трубке TP80E (владелец 07.12) — так же при любой сборке.
    const tubeMarks = S.mark ? markTubeSplit(S.markRows || [], comps(), { tubeMm: kdMarkTubeMm_, tubeName: kdMarkTubeName_, kitTubes: isComplex_() }) : null;
    const kdMarks = tubeMarks ? tubeMarks.rest : allKdMarks;
    const markOps = markTubeOps_(tubeMarks ? tubeMarks.tubes : []);
    if (markOps.heat) dress.push(markOps.heat);
    const marks = S.mark && !allKdMarks.length ? markComps_() : [];
    if (kdMarks.length) {
      dress.push({ type: "insMark", opKey: "insMark", cat: "Монтаж маркировки", label: markLabel(kdMarks), marks: kdMarks });
    } else if (marks.length) {
      dress.push({ type: "insMark", opKey: "insMark", cat: "Монтаж маркировки", label: `Маркировка — ${marks.map((m) => m.art || m.name).join(", ")}`,
        marks: marks.map((m) => ({ art: m.art || m.name || "", name: m.name || "", qty: qtyNum(m) || 1 })) });
    }
    const mkWrap = (slotIndex: number): OpSpec | null => {
      const n = WRAP_SLOTS_[slotIndex];
      const slot = S.wrap.slots[slotIndex];
      const comp = S.wrap.enabled ? getCompById(slot.mat) : null;
      if (!comp) return null;
      const kind = slot.kind === "braid" ? sleeveKind_(comp) : "tape";
      const fix = kind === "tape" ? wrapFixText(slot) : "";
      const segTotal = kind === "tape" && slot.fix === "spiral" ? wrapSegsTotal(slot.segs) : 0;
      const len = (slot.len || "").trim() || (segTotal ? String(segTotal) : "");
      // Правила 6: лента, которую мотают вручную (тканевая, флисовая, изолента), — INS_tape; самозаворачивающаяся — INS_WRAP.
      const tapeCard = opsRules_() && !SELF_WRAP_RE_.test(`${comp.art || ""} ${comp.name || ""} ${comp.title || ""}`) && hasOperation_(TAPE_HAND_CODE_)
        ? TAPE_HAND_CODE_ : "INS_WRAP";
      return { type: "insWrap", opKey: "insWrap" + n, tmplHint: kind === "tape" ? tapeCard : sleeveOnCard_(kind), cat: "Монтаж", wrapKind: kind, ...(kind === "tape" ? {} : longNoNorm_(sleeveOnCard_(kind), len)),
        under: slot.kind === "under",
        label: `Монтаж ${kind === "tape" ? "ленты" : sleeveWord_(kind, "cut", [comp.art || comp.name || ""])} — ${kind === "tape" ? comp.art || comp.name : sleeveArt_(kind, comp.art || comp.name)}${len ? ", " + len + " мм" : ""}${fix ? ", " + fix : ""}`,
        wrapArt: comp.art || comp.name || "", wrapName: comp.name || comp.art || "", wrapLen: len, ...(fix ? { wrapFix: fix } : {}) };
    };
    const wrapOps = (isComplex_() ? [0, 1, 2, 3] : [0]).map(mkWrap).filter((o): o is OpSpec => !!o);
    // Оплётка, трубка ПВХ, гофра — рукава: надеваются до монтажа концов.
    const braidOps = wrapOps.filter((o) => o.wrapKind !== "tape");
    if (!braidOps.length) wrapOps.forEach((o) => { o.under = false; });
    // Оплётка (и лента под ней) надевается до обжима, как трубки (владелец 15.10) — вместе с ними, ниже.
    const slid = [...wrapOps.filter((o) => o.under), ...braidOps];
    if (dress.length && allRjEndpoints_()) {
      const glue = sleeves.harness.some((s) => /ттк|клеев/i.test(`${s.comp.name || ""} ${s.comp.art || ""}`));
      dress.forEach((o) => {
        if (o.opKey === "heatHs" && !glue) o.tmplHint = "HEAT_TYT_short";
        if (o.opKey === "heatHs") o.label = `Усадка термоусадки на хвостовиках RJ — ${hsCount} шт`;
      });
      let lastEp = -1;
      ops.forEach((o, i) => { if (o.epId) lastEp = i; });
      ops.splice(lastEp >= 0 ? lastEp + 1 : ops.length, 0, ...dress);
    } else if (dress.length) {
      const firstB = ops.findIndex((o) => o.side === "B" && o.epId);
      const tinAt = ops.findIndex((o) => o.type === "tin");
      ops.splice(firstB >= 0 ? firstB : (tinAt >= 0 ? tinAt : ops.length), 0, ...dress);
    }
    wrapOps.filter((o) => o.wrapKind === "tape" && !o.under).forEach((o) => ops.push(o));
    const prep = capOps_().concat(foldOps_(), tailPrep);
    if (prep.length) {
      let lastCut = -1;
      ops.forEach((o, i) => { if (/^cutWire/.test(o.type)) lastCut = i; });
      ops.splice(lastCut + 1, 0, ...prep);
    }
    // Трубки и оплётка — после резки и подготовки, до первого обжима, разделки у разъёма или пайки любой стороны: резка
    // трубок, «Надеть трубки (стороны А и В)», оплётка. ТУТ «на пайку» режется после них — её надевает своя операция
    // перед пайкой (иначе её отрезки ушли бы в «Надеть трубки»).
    const on = sleeveOn_(sleeves);
    const cuts = [...sleeveCuts_(sleeves), ...(markOps.cut ? [markOps.cut] : []), ...(markOps.print ? [markOps.print] : [])];
    const ons = [...(on ? [on] : []), ...(markOps.on ? [markOps.on] : [])];
    if (ons.length || cuts.length || slid.length) {
      const prepOp = (o: OpSpec) => /^cutWire/.test(o.type) || o.type === "cutTut" || o.type === "foldCore" || (o.type === "endCap" && !o.side);
      let at = ops.findIndex((o) => !prepOp(o));
      if (at < 0) at = ops.length;
      const solderCut = ops.findIndex((o, i) => i < at && o.opKey === "cutTut");
      const moved = solderCut >= 0 ? ops.splice(solderCut, 1) : [];
      if (moved.length) at -= 1;
      // Правила 3: рукав на весь пучок (трубка ПВХ, оплётка, гофра) — раньше деталей, надеваемых с концов: поверх надетых
      // кожухов и трубок он не пройдёт.
      ops.splice(at, 0, ...cuts, ...(groupRules_() ? [...slid, ...ons] : [...ons, ...slid]), ...moved);
    }
    ops.push(...wireMarkOps_());
    return isComplex_() ? complexGraph_(ops) : ops;
  }
  /** Метки-трубки из состава «Сложной сборки» (владелец 16.10, 713К.4 КБ1 «Маркировка "5" 4/2мм», длина 10–15 мм по КД —
   *  верхняя): резка отрезков (по позициям состава), «Надеть маркировку» до монтажа разъёмов и усадка термоусадочной. Метки
   *  на трубке TP80E (владелец 07.12) печатаются своей операцией (kdPrintOp_), надеваются и усаживаются с прочими. */
  function markTubeOps_(tubes: MarkTube[]): { cut: OpSpec | null; print: OpSpec | null; on: OpSpec | null; heat: OpSpec | null } {
    if (!tubes.length) return { cut: null, print: null, on: null, heat: null };
    const kit = tubes.filter((t) => !t.printedMm), printed = tubes.filter((t) => !!t.printedMm);
    const count = tubes.reduce((n, t) => n + t.spec.qty, 0);
    const title = (t: MarkTube) => `«${t.spec.text || t.spec.target}»`;
    const atConn = tubes.every((t) => t.spec.placeKind === "conn");
    const heat = tubes.filter((t) => t.shrink).reduce((n, t) => n + t.spec.qty, 0);
    return {
      cut: kit.length ? kitMarkCutOp_(kit) : null,
      print: printed.length ? kdPrintOp_(printed) : null,
      on: { type: "insTut", opKey: "onMark", tmplHint: "INS_TUT", cat: "Монтаж", markTube: true, tutCount: count,
        shrinkMaterials: tubeMaterials_(tubes), marks: tubes.map((t) => t.spec),
        label: `Надеть метки${atConn ? " у разъёмов" : ""} — ${tubes.map(title).join(", ")}` },
      heat: heat ? { type: "heatTut", opKey: "heatMark", tmplHint: "HEAT_TYT_short", cat: "Усадка", markTube: true, tutCount: heat,
        shrinkMaterials: tubeMaterials_(tubes.filter((tube) => tube.shrink)),
        label: `Усадка маркировки — ${heat} шт` } : null,
    };
  }
  /** Отрезки метки по позициям (art + длина) и по длинам — для резки и печати. */
  function markTubeParts_(tubes: MarkTube[]) {
    const parts: Array<{ art: string; name: string; count: number; len: string }> = [];
    tubes.forEach((t) => {
      const same = parts.find((p) => p.art === t.art && p.len === t.len);
      if (same) same.count += t.spec.qty; else parts.push({ art: t.art, name: t.name, count: t.spec.qty, len: t.len });
    });
    const segs: Array<{ len: string; count: number }> = [];
    parts.forEach((p) => { const same = segs.find((s) => s.len === p.len); if (same) same.count += p.count; else segs.push({ len: p.len, count: p.count }); });
    const one = parts.every((p) => p.art === parts[0].art) ? parts[0] : null;
    return { parts, segs, one, count: tubes.reduce((n, t) => n + t.spec.qty, 0) };
  }
  /** Резка (и печать на ZCUT-RT660) трубок-меток состава. */
  function kitMarkCutOp_(tubes: MarkTube[]): OpSpec {
    const { parts, segs, one, count } = markTubeParts_(tubes);
    const sizes = tubes.map((t) => `«${t.spec.text || t.spec.target}» ${t.spec.qty > 1 ? `${t.spec.qty}×` : ""}${t.len ? t.len.replace(".", ",") : "?"} мм`).join(", ");
    // Надписи печати (ревью 10.12): по одной на метку изделия, в порядке таблицы — их печатает очередь маркиратора.
    const texts = tubes.flatMap((t) => { const text = (t.spec.text || t.spec.target).trim(); return text ? Array<string>(Math.max(1, Math.ceil(t.spec.qty) || 1)).fill(text) : []; });
    // «Чем печатаем» (10.12): портативный TP80E — карта PRINT_MARK (печать на трубке); маркиратор ZCUT-RT660 — печать и резка
    // (PRINT_MARK_TUBE); нет карты в библиотеке — резка трубки, как раньше. TP80E несёт метки (`marks`): ЭТК даёт печати
    // `fields.marks` — окно печати этикеток; надевание показывает те же метки только таблицей мест (`markPlaces`), второй раз
    // они не считаются. Маркиратор — только надписи (`markTexts`) для строки очереди, без меток в окне этикеток.
    if (markPrinter_() === "portable" && hasTemplateCode_(PRINT_MARK_CODE_)) {
      return { type: "cutTut", opKey: "cutMark", tmplHint: PRINT_MARK_CODE_, tmplWant: PRINT_MARK_CODE_, cat: "Резка", markTube: true,
        label: `Печать маркировки на TP80E — ${sizes}`, marks: tubes.map((t) => t.spec), markTexts: texts,
        tutArt: one ? one.art : "", tutName: one ? one.name : "", tutCount: count, tutSegs: segs, tutParts: parts };
    }
    // Маркиратор номер изделия не подставляет: надпись с «{№}» в его очередь не идёт (шаблон напечатался бы как есть) — см.
    // markSerialPrinterWarnings_.
    const queueTexts = texts.filter((text) => !hasMarkSerial(text));
    const markCode = [MARK_CUT_CODE_, MARK_CUT_CODE_OLD_].find(hasTemplateCode_), printed = !!markCode;
    return { type: "cutTut", opKey: "cutMark", tmplHint: markCode || "CUT_TUT_short", tmplWant: markCode || MARK_CUT_CODE_, cat: "Резка", markTube: true,
      label: `${printed ? "Печать и резка" : "Резка"} маркировки — ${sizes}`, ...(printed && queueTexts.length ? { markTexts: queueTexts } : {}),
      tutArt: one ? one.art : "", tutName: one ? one.name : "", tutCount: count, tutSegs: segs, tutParts: parts };
  }
  /** Печать меток по КД на трубке TP80E (владелец 07.12): Supvan TP80E ОБ.057, карта PRINT_MARK — всегда она (нет карты в
   *  библиотеке — генератор скажет «нет карточки»); трубка — расходник принтера «Термотрубка маркировочная Ø …», не состав;
   *  `marks` — метки (надпись, место, Ø-расходник, длина) для таблицы меток ЭТК и листа номеров задания. */
  function kdPrintOp_(tubes: MarkTube[]): OpSpec {
    const { parts, segs, one, count } = markTubeParts_(tubes);
    const sizes = tubes.map((t) => `«${t.spec.text || t.spec.target}» ${t.spec.qty > 1 ? `${t.spec.qty}×` : ""}Ø ${mmRu(t.printedMm || 0)} × ${t.len.replace(".", ",")} мм`).join(", ");
    return { type: "cutTut", opKey: KD_PRINT_KEY, tmplHint: PRINT_MARK_CODE_, tmplWant: PRINT_MARK_CODE_, cat: "Резка", markTube: true, kdPrint: true,
      label: `Печать маркировки на трубке TP80E — ${sizes}`, marks: tubes.map((t) => t.spec), markTexts: tubes.map((t) => t.spec.text),
      shrinkMaterials: tubeMaterials_(parts), tutArt: one ? one.art : "", tutName: one ? one.name : "", tutCount: count, tutSegs: segs, tutParts: parts };
  }
  /** Что под меткой по КД, мм (владелец 07.12): у разъёма или наконечника — его провода (один — Ø изоляции по справочнику, два и
   *  больше — пучок, кабель — один раз, своим Ø); «Провод …» — этот провод; жгут, изделие и прочее — все провода жгута. 0 — Ø
   *  неизвестен: хотя бы у одного провода под меткой Ø не найден (выводы покупного изделия, провод не из справочника) — пучок без
   *  него был бы тоньше настоящего (07.12). */
  function kdMarkDia_(target: string): number {
    const active = activeWires_();
    const cable = (w: WireEntry) => wireCores_(w) > 1;
    // Кабель — «Наружный диаметр, мм» записи БД.ПРОВ (Ø жилы из таблицы проводов ему не Ø); провод — таблица Ø проводов, нет
    // строки — наружный Ø его записи БД.ПРОВ.
    const dia = (w: WireEntry) => {
      const c = getCompById(w.compId);
      if (!c) return 0;
      const od = cableRecOf_(c)?.od || 0;
      return cable(w) ? od : (Number(lookupWireDia_(c.art)) || Number(lookupWireDia_(c.name)) || od);
    };
    const bundle = (dias: number[]) => (dias.length && dias.every((d) => d > 0) ? bundleDiaMm(dias) : 0);
    const t = target.trim();
    const ep = kdMarkEp_(t);
    if (ep) {
      const under: number[] = [];
      active.forEach((w) => {
        const n = unitCount_(w), cores = Math.max(1, wireCores_(w));
        const hit = new Set<number>();
        for (let k = 0; k < n; k++) if ((["A", "B"] as Side[]).some((side) => unitEndpoint_(w, k, side) === ep)) hit.add(cable(w) ? Math.floor(k / cores) : k);
        hit.forEach(() => under.push(dia(w)));
      });
      if (under.length) return bundle(under);
    }
    const wire = /^Провод\s+(.+)$/i.exec(t);
    if (wire) {
      const key = wire[1].trim().toLowerCase(), byNum = /^W(\d+)$/i.exec(key);
      const hits = byNum ? [active[Number(byNum[1]) - 1]].filter((w): w is WireEntry => !!w)
        : active.filter((w) => { const c = getCompById(w.compId); return !!c && [c.art, c.name].some((x) => (x || "").trim().toLowerCase() === key); });
      if (hits.length) return Math.min(...hits.map(dia)) > 0 ? Math.max(...hits.map(dia)) : 0;
    }
    return bundle(active.flatMap((w) => Array.from({ length: cable(w) ? Math.max(1, Math.round(Number(w.qty) || 1)) : unitCount_(w) }, () => dia(w))));
  }
  /** Резка с разделкой на роторе без станка: Ø кабеля нет в БД.ПРОВ — в ЭТК остаются оба станка карты. */
  function rotaryMachineWarnings_(): string[] {
    return getActiveOps().filter((op) => op.type === "cutWireStrip" && /^CUT_(?:COAX|CABLE)\+/.test(op.tmplHint || "") && !op.machine)
      .map((op) => `${op.label}: Ø кабеля неизвестен — станок резки выберет мастер`);
  }
  /** 12.12: монтаж терминалов в разъём, где у проводов нет номеров гнёзд — все или часть (проект 663К.2: ЭТК выданы с «Распиновки нет в карте»).
   *  Правило одно с сервером (etk_builder `_pinout_warnings`): одна штука (гнездо и так ясно) и RJ (порядок жил) молчат; обжим и пайка
   *  разъёма не проверяются. Текст начинается с `NO_PINOUT_` — по нему пакетная генерация не выдаёт карту. */
  function pinoutWarnings_(): string[] {
    const active = activeWires_();
    return getActiveOps().flatMap((op) => {
      const ep = op.type === "insTerm" && op.epId ? epById_(op.epId) : null;
      if (!ep) return [];
      const conn = ep.connId ? getCompById(ep.connId) : null;
      if (conn && isRjConn_(conn)) return [];
      const routed = new Set(routedWireIdxs_(ep));
      const wires = active.filter((w) => routed.has(w.idx));
      if (wires.reduce((sum, w) => sum + endUnits_(ep, w), 0) <= 1) return [];
      if (powerPair_(wires)) return [];
      const pinned = (w: WireEntry) => (topologyOn_() ? physicalPinsAt_(ep, w).some((p) => !isShieldPos_(w, p.end.unit))
        : corePinsOf_(ep, w.idx).some((p, k) => p != null && !isShieldPos_(w, k)));
      const missing = wires.filter((w) => !pinned(w)).length;
      if (!missing) return [];
      const art = conn ? conn.art || conn.name || "" : "";
      const where = `${endName_(ep)}${ep.label ? ` «${ep.label}»` : ""}${art ? ` (${art})` : ""}`;
      return [`${NO_PINOUT_} — разъём ${where}: провода без номеров гнёзд (${missing} из ${wires.length})`];
    });
  }
  /** Метка-трубка из состава с номером изделия при маркираторе с резкой (ревью 10.12): его очередь номер не подставляет. */
  function markSerialPrinterWarnings_(): string[] {
    if (!S.mark || markPrinter_() === "portable") return [];
    return (S.markRows || []).filter((row) => markRowActive(row) && !markIsTp80e(row.material) && hasMarkSerial(row.text))
      .map((row) => `Метка «${row.text.trim()}» с номером изделия: маркиратор с резкой номер не подставляет — выберите в «Чем печатаем» портативный принтер TP80E`);
  }
  /** B06 (713К.4): резка с разделкой многожильного кабеля на роторе просит свою карту CUT_CABLE+Nstrip; пока её нет в
   *  библиотеке, в ЭТК стоит коаксиальная карта ротора — сказать об этом в документе (предупреждение сборки хранится в ЭТК,
   *  видно на листе и в печати), а не только пометкой в схеме ПФ генератора.
   *  Правило одно с сервером (etk_builder `_cable_cut_card_warnings`), «Проверка» показывает то, что он запишет:
   *  операция просит CUT_CABLE+… (`cardWant`), её карта — коаксиальная карта ротора CUT_COAX+… (карту не коакса технолог
   *  выбрал сам — молчим); кабели — строки «Кабели» с той же маркой и наименованием, что режет операция. */
  function cableCardWarnings_(): string[] {
    const active = activeWires_();
    const key = (w: WireEntry) => { const c = getCompById(w.compId); return `${c ? c.art : ""}\u0000${c ? c.name : ""}`; };
    return getActiveOps().filter((op) => op.type === "cutWireStrip" && /^CUT_CABLE\+/i.test((op.tmplWant || "").trim()))
      .flatMap((op) => {
        const row = opRow(op);
        const tmpl = (D.templates || []).find((t) => t.id === row.templateId);
        const code = tmpl ? String(tmpl.title || "").split("|")[0].trim() : (row.matched?.opNumber || "").trim();
        if (!/^CUT_COAX\+/i.test(code)) return [];
        const set = new Set(op.wireIdxs || []);
        const own = new Set(active.filter((w) => set.has(w.idx)).map(key));
        const nums = active.flatMap((w, n) => (own.has(key(w)) ? [n + 1] : []));
        if (!nums.length) return [];
        return [`${nums.length > 1 ? "Кабели" : "Кабель"} ${nums.join(", ")}: карты резки многожильного кабеля с разделкой нет — в ЭТК показана карта резки коаксиального кабеля`];
      });
  }
  /** Метки TP80E, у которых Ø под меткой неизвестен (07.12): трубка взята самая большая — предупредить, а не молча. */
  function kdMarkDiaWarnings_(): string[] {
    if (!S.mark) return [];
    const big = KD_MARK_TUBE_SIZES_MM[KD_MARK_TUBE_SIZES_MM.length - 1];
    return (S.markRows || []).filter((row) => markRowActive(row) && markIsTp80e(row.material) && !(kdMarkDia_(row.target) > 0))
      .map((row) => `Ø под меткой «${row.text.trim() || row.target.trim()}» неизвестен — взята трубка Ø ${mmRu(big)}`);
  }
  /** Имя разъёма в метках по КД: обозначение, без него — имя конца («Б1»); занято оно обозначением другого разъёма — ключ
   *  («В1»), чтобы два разъёма не звались одинаково (по прежним правилам имя и ключ — одно и то же). */
  const markName_ = (ep: Endpoint): string => {
    const own = (ep.label || "").trim(), name = own || endName_(ep);
    return !own && name !== endKey_(ep) && S.endpoints.some((e) => (e.label || "").trim() === name) ? endKey_(ep) : name;
  };
  const markEp_ = (target: string): Endpoint | null => S.endpoints.find((ep) => markTargetIs(target, markName_(ep))) || null;
  /** Разъём (или наконечник с обозначением) метки по «Что маркируем»: «Разъём X1 (DB-9F)». */
  function kdMarkEp_(target: string): Endpoint | null {
    if (!target || target === WHOLE_HARNESS) return null;
    return markEp_(target);
  }
  /** Ø трубки TP80E под метку по КД (KD_MARK_TUBE_SIZES_MM по Ø под меткой). */
  const kdMarkTubeMm_ = (row: MarkRow): number => kdMarkTubeMm(kdMarkDia_(row.target));
  /** Трубка TP80E этого Ø — как у маркировки проводов: трубка справочника БД.МАТ этого Ø (светлая первой; позиции состава не
   *  берём — трубка расходник, не состав), нет такой — «Трубка термоусаживаемая маркировочная Ø …». */
  const kdMarkTubeName_ = (mm: number): string =>
    wireMarkTubeBySize((D.markMats || []).filter((m) => !m.archived && markIsTube(m.name)).map((m) => m.name), mm) || markerTubeName(mm);
  // ── Маркировка проводов «откуда → куда» (владелец 26.10, 708К.5 п.8) ──
  const wireMarksOn_ = () => isComplex_() && !!S.wireMarks?.enabled;
  /** Лазер ОБ.019 (владелец 20.11): надписи — в операциях резки, печатной маркировки нет. */
  const laserOn_ = () => wireMarksOn_() && wireMarkKindOf(S.wireMarks) === "laser";
  /** Обозначение разъёма в метке: надпись его метки изделия (10.12, G14: «A6», «I3» — как на ветви), иначе то, что задал
   *  технолог («XS1»), иначе X1, X2… подряд — сторона А, потом В, как в схеме ПФ. */
  const xDesig_ = (ep: Endpoint) => {
    const own = (ep.label || "").trim(), name = markName_(ep);
    const mark = S.mark ? (S.markRows || []).find((row) => row.text.trim() && !/[|{]/.test(row.text) && markTargetIs(row.target, name)) : undefined;
    return mark?.text.trim() || own || `X${[...endpointsOnSide_("A"), ...endpointsOnSide_("B")].findIndex((e) => e.id === ep.id) + 1}`;
  };
  /** Конец жилы у разъёма: «X1.1»; не у разъёма — null. Без прохода через сросток. */
  function wireMarkPin_(w: WireEntry, k: number, side: Side): string | null {
    if (topologyOn_()) {
      const at = physicalAt_({ idx: w.idx, unit: k, side });
      const ep = at.kind === "pin" ? epById_(at.epId) : null;
      return ep && at.kind === "pin" ? `${xDesig_(ep)}.${at.pin}` : null;
    }
    if (endJoined(S, w.idx, k, side)) return null;
    const ep = unitEndpoint_(w, k, side);
    const pin = ep ? corePinsOf_(ep, w.idx)[k] : null;
    return ep && pin != null ? `${xDesig_(ep)}.${pin}` : null;
  }
  /** Конец в сростке (10.12, G14): внутреннее имя сростка («С1») на метку не идёт — путалось с меткой ветви «C». Своё имя по
   *  чертежу («Spl1») — оно; иначе через сросток — контакт разъёма на другом конце (один — «X2.3»; несколько — их разъёмы через
   *  «/»); разъёмов за сростком нет — имя сростка. `own` — конец самой жилы (его не считаем). */
  function wireMarkThroughSplice_(sp: Splice, own: WireEnd): string {
    if ((sp.name ?? "").trim()) return spliceName(S, sp);
    const pins = [...new Set(sp.ends.filter((e) => !(e.idx === own.idx && e.unit === own.unit)).flatMap((e) => {
      const w = activeWires_().find((x) => x.idx === e.idx);
      const other: Side = e.side === "A" ? "B" : "A";
      const pin = w ? wireMarkPin_(w, e.unit, other) : null;
      return pin ? [pin] : [];
    }))];
    if (pins.length === 1) return pins[0];
    if (pins.length > 1) return [...new Set(pins.map((pin) => pin.replace(/\.[^.]*$/, "")))].join("/");
    return spliceName(S, sp);
  }
  /** Конец жилы для метки: «X1.1» (разъём и контакт), через сросток — разъём за ним; свободный конец и не заданный — причина. */
  function wireMarkEnd_(w: WireEntry, k: number, side: Side): { text: string } | { why: string } {
    if (topologyOn_()) {
      const at = physicalAt_({ idx: w.idx, unit: k, side });
      if (at.kind === "splice") { const sp = (S.splices || []).find((x) => x.id === at.spliceId); return { text: sp ? wireMarkThroughSplice_(sp, { idx: w.idx, unit: k, side }) : at.label }; }
      const pin = wireMarkPin_(w, k, side);
      return pin ? { text: pin } : { why: `свободный конец ${endRu_(side)}` };
    }
    const join = endJoined(S, w.idx, k, side);
    if (join === "tail") return { why: `свободный конец ${endRu_(side)}` };
    if (join === "splice") { const sp = (S.splices || []).find((x) => x.ends.some((e) => e.idx === w.idx && e.unit === k && e.side === side)); return { text: sp ? wireMarkThroughSplice_(sp, { idx: w.idx, unit: k, side }) : "С?" }; }
    const pin = wireMarkPin_(w, k, side);
    return pin ? { text: pin } : { why: `конец ${endRu_(side)} не задан` };
  }
  /** Провода с известными обоими концами (по две метки на каждый) и пропущенные с причиной. */
  function wireMarkList_(): { rows: WireMarkRow[]; skipped: WireMarkSkip[] } {
    const rows: WireMarkRow[] = [], skipped: WireMarkSkip[] = [];
    if (!wireMarksOn_()) return { rows, skipped };
    activeWires_().forEach((w, pos) => {
      const n = unitCount_(w);
      for (let k = 0; k < n; k++) {
        const key = wireMarkKey(w.idx, k), num = n > 1 ? `${pos + 1}.${k + 1}` : `${pos + 1}`;
        const a = wireMarkEnd_(w, k, "A"), b = wireMarkEnd_(w, k, "B");
        if ("text" in a && "text" in b) rows.push(wireMarkRow(key, w.idx, k, num, a.text, b.text, S.wireMarks?.texts));
        else skipped.push({ key, num, reason: [a, b].flatMap((x) => ("why" in x ? [x.why] : [])).join(", ") });
      }
    });
    return { rows, skipped };
  }
  /** Трубки под маркировку проводов: позиции состава, затем БД.МАТ (без повторов). */
  function wireMarkTubeOptions_(): string[] {
    // Позиции состава с готовой надписью («Маркировка "5" 4/2мм») — трубки под один разъём, а не под провода: не берём.
    const kit = markComps_().filter((c) => markIsTube(`${c.name || ""} ${c.art || ""}`) && !/["«"][^"»"]+["»"]/.test(c.name || c.art || "")).map((c) => c.art || c.name || "");
    return [...new Set([...kit, ...(D.markMats || []).filter((m) => !m.archived && markIsTube(m.name)).map((m) => m.name)].filter(Boolean))];
  }
  /** Трубки в выбор формы (10.12, G15): только те, что налезут на самый толстый маркируемый провод (до усадки ≥ Ø + 0,5 мм) и
   *  сядут плотно (после усадки ≤ Ø); таких нет — все, что налезут; не налезет ни одна или Ø неизвестен — все (ревью 10.12:
   *  пустой список прятал выбор; форма говорит wireMarkTubeNote_). */
  function wireMarkTubeFit_(rows: WireMarkRow[]): { tubes: string[]; misfit: boolean } {
    const all = wireMarkTubeOptions_();
    const dia = wireMarkDia_(rows);
    if (!(dia > 0)) return { tubes: all, misfit: false };
    const sized = all.map((name) => ({ name, size: markTubeSize(name) }));
    const onto = sized.filter((x) => !!x.size && x.size.before >= dia + WIRE_MARK_TUBE_MARGIN_MM - 1e-9);
    const tight = onto.filter((x) => x.size!.after <= dia + 1e-9);
    if (!onto.length) return { tubes: all, misfit: all.length > 0 };
    return { tubes: (tight.length ? tight : onto).map((x) => x.name), misfit: false };
  }
  function wireMarkTubeChoices_(rows: WireMarkRow[]): string[] { return wireMarkTubeFit_(rows).tubes; }
  /** Подсказка к списку трубок: ни одна не налезет на провод — список полный, выбор за технологом. */
  function wireMarkTubeNote_(rows: WireMarkRow[]): string { return wireMarkTubeFit_(rows).misfit ? "ни одна трубка не подходит по Ø" : ""; }
  /** Ø изоляции самого толстого из маркируемых проводов (0 — неизвестен): по нему трубка «по Ø провода» и запомненный Ø. */
  function wireMarkDia_(rows: WireMarkRow[]): number {
    const idxs = new Set(rows.map((r) => r.idx));
    return Math.max(0, ...activeWires_().filter((w) => idxs.has(w.idx)).map((w) => { const c = getCompById(w.compId); return c ? (Number(lookupWireDia_(c.art)) || Number(lookupWireDia_(c.name)) || 0) : 0; }));
  }
  /** Чем печатать маркировку проводов: трубка — выбранного, запомненного или ближайшего к Ø провода Ø TP80E, лента — ширины. */
  const wireMarkMedia_ = (rows: WireMarkRow[]) => markMediaOf(S.wireMarks, wireMarkDia_(rows));
  /** Трубка маркировки и Ø её печати (ревью 20.11). Ø, выбранный в списке, — всегда он: трубка этого Ø из состава и БД.МАТ, нет
   *  такой — «Трубка термоусаживаемая маркировочная Ø …». «По Ø провода» (и запомненный Ø): трубка этого Ø, нет такой — по Ø изоляции самого
   *  толстого провода, и Ø печати — её. Трубка, выбранная вручную, — она; Ø печати — выбранный, иначе её. */
  function wireMarkTubePick_(rows: WireMarkRow[]): { tube: string; media: MarkMedia | null } {
    const media = wireMarkMedia_(rows);
    if (media?.kind !== "tube") return { tube: "", media };
    const explicit = !!(S.wireMarks?.tubeMm || "").trim();
    const own = (tube: string): MarkMedia => { const mm = tubeBeforeShrink(tube); return mm ? { kind: "tube", sizeMm: mm } : media; };
    const chosen = (S.wireMarks?.mat || "").trim();
    if (chosen) return { tube: chosen, media: explicit ? media : own(chosen) };
    const sized = wireMarkTubeBySize(wireMarkTubeOptions_(), media.sizeMm);
    if (sized) return { tube: sized, media };
    if (explicit) return { tube: markerTubeName(media.sizeMm), media };
    const picked = pickWireMarkTube(wireMarkTubeOptions_(), wireMarkDia_(rows));
    return { tube: picked, media: picked ? own(picked) : media };
  }
  /** Трубка маркировки проводов (wireMarkTubePick_). */
  const wireMarkTube_ = (rows: WireMarkRow[]): string => wireMarkTubePick_(rows).tube;
  /** Провода, у которых конец обжимается на станке при резке: трубка маркировки на готовый терминал не налезет. Номера через запятую. */
  function wireMarkCrimpNote_(rows: WireMarkRow[]): string {
    const active = activeWires_();
    const nums = rows.filter((r) => { const w = active.find((x) => x.idx === r.idx); return !!w && (["A", "B"] as Side[]).some((side) => epCrimpAtCut_(unitEndpoint_(w, r.unit, side))); }).map((r) => r.num);
    const list = nums.length > 6 ? `${nums.slice(0, 6).join(", ")} и ещё ${nums.length - 6}` : nums.join(", ");
    if (!nums.length) return "";
    const head = `У ${nums.length} ${nums.length === 1 ? "провода" : "проводов"} конец обжимается при резке (№ ${list})`;
    const kind = wireMarkKindOf(S.wireMarks);
    return kind === "laser" ? `${head} — их режет станок с обжимом, лазер ОБ.019 их не маркирует`
      : `${head} — ${kind === "tape" ? "лента маркировки наклеивается до терминала" : "трубка маркировки на готовый терминал не наденется"}`;
  }
  /** Карта печати маркировки проводов (владелец 20.11): Supvan TP80E ОБ.057 — PRINT_MARK; нет её в библиотеке — карты Godex,
   *  как до 20.11. */
  const tp80eCard_ = () => hasTemplateCode_(PRINT_MARK_CODE_);
  /** «Чем печатаем» метки-трубки состава (10.12): выбор формы, иначе код операции расчёта (PRINT_MARK — портативный TP80E),
   *  иначе маркиратор с резкой, как до 10.12. */
  function markPrinter_(): MarkPrinter {
    return S.markPrint || markPrinterOfCalc((D.calcOps || []).map((o) => o.code)) || "tube";
  }
  /** Печать и резка → надеть на провода (до терминалов) → усадка; прозрачная трубка поверх — своими тремя операциями
   *  (wireMarkCoverOps_). Нет известных концов — ничего. */
  function wireMarkOps_(): OpSpec[] {
    if (laserOn_()) return [];
    const { rows } = wireMarkList_();
    if (!rows.length) return [];
    const cfg = S.wireMarks!;
    const media = wireMarkMedia_(rows);
    if (media?.kind === "tape") return withWireMarkCover_(wireMarkTapeOps_(rows, media), rows, media);
    const { tube, media: tubeMedia } = wireMarkTubePick_(rows);
    const nk = (v: string) => v.trim().toLowerCase().replace(/\s+/g, " ");
    const comp = tube ? comps().find((c) => nk(c.art || "") === nk(tube) || nk(c.name || "") === nk(tube)) : undefined;
    const art = comp ? comp.art || comp.name || tube : tube, name = comp ? comp.name || comp.art || tube : tube;
    const len = (cfg.len || "").trim() || WIRE_MARK_LEN_MM, dist = (cfg.dist || "").trim() || WIRE_MARK_DIST_MM;
    const count = rows.length * 2, texts = wireMarkTexts(rows);
    const markCode = tp80eCard_() ? PRINT_MARK_CODE_ : [MARK_CUT_CODE_, MARK_CUT_CODE_OLD_].find(hasTemplateCode_);
    const common = { markTube: true, wireMarks: true, markDist: dist, shrinkMaterials: [{ art, name }], ...(tubeMedia ? { markMedia: tubeMedia } : {}) };
    const out: OpSpec[] = [
      { ...common, type: "cutTut", opKey: "cutWireMark", tmplHint: markCode || "CUT_TUT_short", tmplWant: markCode || MARK_CUT_CODE_, cat: "Резка", markTexts: texts,
        label: `${markCode ? "Печать и резка" : "Резка"} маркировки проводов — ${count} шт × ${len.replace(".", ",")} мм`,
        tutArt: art, tutName: name, tutCount: count, tutSegs: [{ len, count }], tutParts: [{ art, name, count, len }] },
      { ...common, type: "insTut", opKey: "onWireMark", tmplHint: "INS_TUT", cat: "Монтаж", tutCount: count,
        label: `Надеть маркировку на провода — ${count} шт, ${dist.replace(".", ",")} мм от конца` },
    ];
    if (markTubeShrinks(`${name} ${art}`)) {
      out.push({ ...common, type: "heatTut", opKey: "heatWireMark", tmplHint: "HEAT_TYT_short", cat: "Усадка", tutCount: count, label: `Усадка маркировки проводов — ${count} шт` });
    }
    return tubeMedia ? withWireMarkCover_(out, rows, tubeMedia) : out;
  }
  /** Лента маркиратора (владелец 20.11): печать этикеток и наклейка на провода; лента — расходник маркиратора, не состав,
   *  усадки нет. Ключи операций те же, что у трубки, — схема ПФ и сохранённые маршруты их узнают. */
  function wireMarkTapeOps_(rows: WireMarkRow[], media: MarkMedia): OpSpec[] {
    const cfg = S.wireMarks!;
    const len = (cfg.len || "").trim() || WIRE_MARK_LEN_MM, dist = (cfg.dist || "").trim() || WIRE_MARK_DIST_MM;
    const count = rows.length * 2, tape = `Лента ${mmRu(media.sizeMm)} мм`;
    const common = { markTube: true, wireMarks: true, markDist: dist, shrinkMaterials: [], markMedia: media };
    const printCode = tp80eCard_() ? PRINT_MARK_CODE_ : hasTemplateCode_("PRINT_MARK_LABEL") ? "PRINT_MARK_LABEL" : "CUT_TUT_short";
    return [
      { ...common, type: "cutTut", opKey: "cutWireMark", tmplHint: printCode, tmplWant: tp80eCard_() ? PRINT_MARK_CODE_ : "PRINT_MARK_LABEL",
        cat: "Резка", markTexts: wireMarkTexts(rows), label: `Печать маркировки проводов на ленте ${mmRu(media.sizeMm)} мм — ${count} шт × ${len.replace(".", ",")} мм`,
        tutArt: tape, tutName: tape, tutCount: count, tutSegs: [{ len, count }], tutParts: [{ art: tape, name: tape, count, len }] },
      { ...common, type: "insTut", opKey: "onWireMark", tmplHint: hasTemplateCode_("INS_MARK_LABEL") ? "INS_MARK_LABEL" : "INS_TUT", cat: "Монтаж", tutCount: count,
        label: `Наклеить маркировку на провода — ${count} шт, ${dist.replace(".", ",")} мм от конца` },
    ];
  }
  /** Прозрачные трубки на выбор поверх метки: позиции состава, затем БД.МАТ (pickCoverTube оставит прозрачные ТУТ). */
  function wireMarkCoverOptions_(): Array<{ art: string; name: string }> {
    const kit = comps().map((c) => ({ art: c.art || c.name || "", name: c.name || c.art || "" }));
    const ref = (D.markMats || []).filter((m) => !m.archived).map((m) => ({ art: m.art || m.name, name: m.name }));
    const seen = new Set<string>();
    return [...kit, ...ref].filter((item) => item.name && !seen.has(item.name.toLowerCase()) && !!seen.add(item.name.toLowerCase()));
  }
  /** «Покрыть прозрачной трубкой» (владелец 20.11; контракт с сервером T1, etk_builder MARK_COVER_KEYS): отрезок прозрачной ТУТ
   *  на каждую метку длиной метка + 10 мм — резка на ОБ.018 (ПФ «Нарезанные трубки»), надеть сразу после метки, усадка после
   *  неё. Ø — над проводом (лента) или над трубкой маркиратора (трубка). Без флагов `markTube` / `wireMarks`: это не метка. */
  function wireMarkCoverOps_(rows: WireMarkRow[], media: MarkMedia): OpSpec[] {
    const cfg = S.wireMarks!;
    if (!wireMarkCoverOn(cfg)) return [];
    const count = rows.length * 2, len = wireMarkCoverLen(cfg);
    const over = media.kind === "tube" ? media.sizeMm : wireMarkDia_(rows);
    const tube = pickCoverTube(wireMarkCoverOptions_(), over);
    const part = { art: tube.art, name: tube.name, count, len };
    const common = { tutArt: tube.art, tutName: tube.name, tutCount: count, shrinkMaterials: [{ art: tube.art, name: tube.name }], coverMm: tube.mm };
    return [
      { ...common, type: "cutTut", opKey: "cutWireMarkCover", tmplHint: "CUT_TUT_short", cat: "Резка", tutSegs: [{ len, count }], tutParts: [part],
        label: `Резка прозрачной трубки поверх маркировки — ${tube.name}, ${count} шт × ${len.replace(".", ",")} мм` },
      { ...common, type: "insTut", opKey: "onWireMarkCover", tmplHint: "INS_TUT", cat: "Монтаж",
        label: `Надеть прозрачную трубку поверх маркировки — ${count} шт` },
      { ...common, type: "heatTut", opKey: "heatWireMarkCover", tmplHint: "HEAT_TYT_short", cat: "Усадка",
        label: `Усадка прозрачной трубки поверх маркировки — ${count} шт` },
    ];
  }
  /** Операции метки и её прозрачной трубки по порядку: печать, резка трубки, надеть метку, надеть трубку, усадка метки, усадка трубки. */
  function withWireMarkCover_(ops: OpSpec[], rows: WireMarkRow[], media: MarkMedia): OpSpec[] {
    const [cut, on, heat] = wireMarkCoverOps_(rows, media);
    if (!cut) return ops;
    const out = [...ops];
    out.splice(1, 0, cut);
    out.splice(out.findIndex((o) => o.opKey === "onWireMark") + 1, 0, on);
    out.push(heat);
    return out;
  }
  // ── Схема ПФ «Сложной сборки» (владелец 16.10, 713К.4 КБ1: «остальное сам додумай») ──
  /** Слоты оплётки формы (вид «оплётка», материал выбран); `kind` — рукав по материалу: оплётка, трубка ПВХ или гофра. */
  function braidSlots_(): Array<{ comp: Comp; len: string; kind: SleeveKind }> {
    if (!S.wrap.enabled) return [];
    return S.wrap.slots.slice(0, isComplex_() ? 4 : 1).flatMap((slot) => {
      const comp = slot.kind === "braid" && !trunkSlot_(slot) ? getCompById(slot.mat) : null;
      return comp && !shrinkLayerComp_(comp) ? [{ comp, len: (slot.len || "").trim(), kind: sleeveKind_(comp) }] : [];
    });
  }
  /** Слои-термоусадки (G2): на ветви (`where` нет) и на ствол; длина — отрезок на ствол или «на изделие» для ветвей. */
  function shrinkLayers_(): Array<{ comp: Comp; len: string; trunk: boolean }> {
    if (!S.wrap.enabled) return [];
    return S.wrap.slots.slice(0, 4).flatMap((slot) => {
      const comp = slot.kind === "braid" ? getCompById(slot.mat) : null;
      return comp && shrinkLayerComp_(comp) ? [{ comp, len: (slot.len || "").trim().replace(",", "."), trunk: isTrunkSlot_(slot) }] : [];
    });
  }
  /** Слой «на ствол» (G1): только «Сложная сборка» по правилам 17.12 — иначе слой режется на ветви, как раньше. */
  const trunkSlot_ = (slot: WrapSlot) => isComplex_() && newRules_() && isTrunkSlot_(slot);
  /** Рукава на ствол: по отрезку длины по чертежу на изделие. */
  function trunkSlots_(): TrunkSleeve[] {
    if (!S.wrap.enabled) return [];
    return S.wrap.slots.slice(0, 4).flatMap((slot) => {
      const comp = trunkSlot_(slot) ? getCompById(slot.mat) : null;
      return comp && !shrinkLayerComp_(comp) ? [{ comp, len: (slot.len || "").trim().replace(",", "."), kind: sleeveKind_(comp), ...(sheetRules_() ? { gapA: (slot.gapA || "").trim(), gapB: (slot.gapB || "").trim() } : {}) }] : [];
    });
  }
  /** Бандаж формы: «Сложная сборка» по правилам 17.12, включён. */
  const lace_ = (): LaceState | null => (isComplex_() && newRules_() && S.lace?.on ? S.lace : null);
  /** Заливка компаундом формы (G3): «Сложная сборка» по правилам 3; нет поля — включена, если в составе есть компаунд. */
  const pot_ = (): PotState | null => {
    if (!isComplex_() || !groupRules_()) return null;
    if (S.pot) return S.pot.on ? S.pot : null;
    // Сама заливка включается, только когда есть что заливать (паяные одноконтактные концы): компаунд при одном обжиме
    // не списывается «0 мест».
    return compoundRows_(comps()).length && S.endpoints.some(potAuto_) ? { on: true, mat: "", conns: null } : null;
  };
  /** Концы, которые заливаются сами (выбора нет): паяные одноконтактные — банан, наконечник. */
  const potAuto_ = (ep: Endpoint) => ep.method === "solder" && !!ep.connId && !multiContact_(ep);
  const connArtOf_ = (ep: Endpoint) => { const c = ep.connId ? getCompById(ep.connId) : null; return c ? c.art || c.name || "" : ""; };
  /** Концы заливки по порядку разъёмов (сторона А, потом В). */
  function potEndList_(): Endpoint[] {
    const pot = pot_();
    if (!pot) return [];
    const order = [...endpointsOnSide_("A"), ...endpointsOnSide_("B")];
    return potEnds_(order, pot, connArtOf_, potAuto_);
  }
  /** Операция заливки: после последней пайки (или сборки корпуса) залитых концов, в её ПФ. */
  function withPot_(ops: OpSpec[], finalKey: string): OpSpec[] {
    const pot = pot_();
    if (!pot) return ops;
    const ends = potEndList_(), ids = new Set(ends.map((e) => e.id));
    // Концов нет — операции нет (форма с включённой заливкой без концов — ошибка сборки, potProblem_).
    if (!ends.length) return ops;
    const comp = potMaterial_(comps(), pot).comp;
    // Штекеры «банан»: корпус надвигает карта пайки (SDR_BANANA), компаунд льют во вход провода собранного корпуса.
    const where = ends.every((e) => /banana|банан/i.test(connArtOf_(e))) ? "во вход провода собранных корпусов штекеров" : "";
    // Правила 5: концы двух сторон с одинаковыми обозначениями — диапазоном на каждую сторону («X1…X10 (сторона А), X1…X10 (сторона В)»).
    const sidesOf = (["A", "B"] as Side[]).map((side) => ({ side, names: ends.filter((e) => e.side === side).map(epBare_) })).filter((x) => x.names.length);
    const listText = sheetRules_() && sidesOf.length > 1 ? sidesOf.map((x) => `${rangeText_(x.names)} (сторона ${endRu_(x.side)})`).join(", ") : "";
    const op = { ...potOp_(comp, ends.map(epName_), comp ? qtyNum(comp) : 0, where, listText), potEnds: ends.map((e) => e.id) };
    // Заливают собранный и принятый конец (ТУТ не надвигают на незастывший компаунд). ПФ заливки: все залитые концы в одном
    // ПФ — в нём; в разных (ветви, сростки в стволе) — в изделии, куда сходятся все ПФ (ревью 1495). Место — после пайки и
    // сборки корпуса залитых концов этого ПФ и после всех его усадок (ТУТ на чашках, слой на ветвь), до монтажа маркировки.
    const covered = (o: OpSpec) => (o.type === "solderConn" || o.type === "insHousing") && [o.epId, ...(o.epIds || [])].some((id) => !!id && ids.has(id));
    const pfs = new Set(ops.filter(covered).map((o) => o.pf || finalKey));
    const pf = pfs.size === 1 ? [...pfs][0] : finalKey;
    const mark = (o: OpSpec) => o.type === "insMark" || !!o.markTube;
    let at = -1;
    ops.forEach((o, i) => { if ((o.pf || finalKey) === pf && !mark(o) && (covered(o) || o.type === "heatTut")) at = i; });
    if (at < 0) {
      // В ПФ нет ни пайки залитых концов, ни усадок: перед маркировкой ПФ, иначе в его конце.
      const own = ops.map((o, i) => ((o.pf || finalKey) === pf ? i : -1)).filter((i) => i >= 0);
      const firstMark = own.find((i) => mark(ops[i]));
      at = firstMark !== undefined ? firstMark - 1 : own.length ? own[own.length - 1] : ops.length - 1;
    }
    return [...ops.slice(0, at + 1), { ...op, pf }, ...ops.slice(at + 1)];
  }
  /** Заливка включена, а залить нечего — ошибка сборки (не принимается с причиной): компаунд списался бы без мест. */
  function potProblem_(): string {
    return pot_() && !potEndList_().length
      ? "Заливка компаундом: не отмечены концы, которые заливаются, — отметьте разъёмы в «Заливке компаундом» или выключите заливку." : "";
  }
  /** Предупреждения заливки (G3): нет компаунда, количества или карты. */
  function potWarnings_(): string[] {
    const pot = pot_();
    if (!pot) return [];
    const out: string[] = [];
    const mat = potMaterial_(comps(), pot);
    if (mat.gone) out.push(`Заливка компаундом: выбранного компаунда «${pot.mat}» нет в составе — выберите строку компаунда.`);
    else if (!mat.comp) out.push("Заливка компаундом: в составе нет компаунда — добавьте строку в состав, иначе в комплект он не попадёт.");
    else if (!(qtyNum(mat.comp) > 0)) out.push(`Заливка компаундом: у строки «${mat.comp.art || mat.comp.name}» не задано количество — компаунд берётся из состава.`);
    if (!hasTemplateCode_(POT_CODE_)) out.push(`Нет карты ${POT_CODE_} «Заливка компаундом» в библиотеке шаблонов — заливка не попадёт в ЭТК.`);
    return out;
  }
  /** Одинаковые концы одного ПФ — операцией «× N» (G3, tcGenGroups): подписи конца и операции. */
  function groupEnds_(ops: OpSpec[]): OpSpec[] {
    const at = (side: Side, ord: number) => endpointsOnSide_(side)[ord - 1] || null;
    const ownerOf = (op: OpSpec) => op.epId || (op.side && op.ord && !op.crimpEpId && !op.crimpEpIds ? at(op.side, op.ord)?.id || null : null);
    const endSig = (id: string): string | null => {
      const ep = epById_(id);
      if (!ep || !ep.connId) return null;
      const { id: _id, label: _label, kdBranch: _branch, pinChecked: _checked, pins: _pins, wireIdxs: _w, side: _side, methodAuto: _auto, termAuto: _term, tutOffBySeed: _seed, ...rest } = ep;
      const wires = activeWires_().filter((w) => routedWireIdxs_(ep).includes(w.idx)).map((w) => {
        const comp = getCompById(w.compId);
        // Контакты — по жиле кабеля (какая жила какой копии провода — не важно: копии одинаковые), не по номеру копии.
        const cores = Math.max(1, wireCores_(w));
        const pins = corePinsOf_(ep, w.idx).flatMap((p, k) => (p != null ? [`${k % cores}:${p}`] : [])).sort();
        return [comp ? comp.art || comp.name || "" : w.compId, w.length, endUnits_(ep, w), pins.join(","), shieldPinsAt_(ep, w).join(",")];
      }).filter((x) => Number(x[2]) > 0 || x[4]);
      if (!wires.length) return null;
      return JSON.stringify([rest, wires, housingPartsAt_(ep).map((p) => [p.art, p.role])]);
    };
    const opSig = (op: OpSpec) => {
      const { opKey, label: _label, epId: _epId, ord: _ord, firstTerm: _first, pf: _pf, ...rest } = op;
      return JSON.stringify([rest, templateIdFor(op), S.times[opKey] || null, S.manualTemplates.includes(opKey)]);
    };
    const nameOf = (id: string) => { const ep = epById_(id); return ep ? epBare_(ep) : id; };
    const sideWord = (op: OpSpec) => {
      const ep = op.epId ? epById_(op.epId) : null;
      return ep && epBare_(ep) !== endName_(ep) ? `сторона ${endRu_(ep.side)}` : "";
    };
    return groupEndOps_(ops, { ownerOf, endSig, opSig, nameOf, sideWord });
  }
  const sleeveWords_: SleeveWords = {
    on: (kind, art) => sleeveWord_(kind, "on", [art]), art: (kind, art) => sleeveArt_(kind, art), onCard: (kind) => sleeveOnCard_(kind),
  };
  /** Предупреждения 2РМ и деталей корпуса (G2): разъём узнан по артикулу; деталь «корпус» без однозначного разъёма;
   *  выбранной детали нет в составе. */
  function housingWarnings_(): string[] {
    if (!housingRules_()) return [];
    const out: string[] = [];
    S.endpoints.filter((e) => e.method === "solder" && e.connId).forEach((e) => {
      const conn = getCompById(e.connId), rm = rmConn_(conn);
      if (rm && !hasTemplateCode_(SDR_2RM_CODE_)) out.push(`Разъём ${epName_(e)} (${conn!.art || conn!.name}) — 2РМ / 2РМТ, а карты ${SDR_2RM_CODE_} в библиотеке нет — пайка идёт по прежней карте.`);
      else if (rm && !rm.byBase && !e.sdrTmpl) out.push(`Разъём ${epName_(e)} (${conn!.art || conn!.name}) распознан по артикулу как 2РМ / 2РМТ — проверьте: пайка «Пайка разъёма 2РМ / 2РМТ», патрубок «Монтаж патрубка 2РМ / 2РМТ».`);
      if (rm && hasTemplateCode_(SDR_2RM_CODE_)) {
        // Карта, выбранная вручную до 17.12 (SDR_GX16 «за неимением»), не меняется сама — сказать, что для 2РМ есть своя.
        const own = getActiveOps().filter((o) => o.epId === e.id && (o.type === "solderConn" || (o.type === "insHousing" && o.opKey.startsWith("housing"))));
        own.forEach((o) => {
          const want = o.type === "solderConn" ? SDR_2RM_CODE_ : HOUSING_2RM_CODE_, code = templateCode_(templateIdFor(o));
          if (code && code.toLowerCase() !== want.toLowerCase() && hasTemplateCode_(want))
            out.push(`Разъём ${epName_(e)} — 2РМ / 2РМТ: у операции «${o.label}» выбрана карта ${code}, для 2РМ есть ${want} — выберите её.`);
        });
      }
      // D-Sub высокой плотности (правила 3): карта, выбранная вручную раньше (SDR_DB), сама не меняется — сказать про SDR_DH.
      const hdConn = !!e.connId && isHdDsub_(`${getCompById(e.connId)?.art || ""} ${getCompById(e.connId)?.name || ""} ${getCompById(e.connId)?.title || ""}`);
      if (groupRules_() && hdConn && hasTemplateCode_("SDR_DH")) {
        getActiveOps().filter((o) => o.epId === e.id && o.type === "solderConn").forEach((o) => {
          const code = templateCode_(templateIdFor(o)) || o.tmplHint || "";
          if (code && code.toLowerCase() !== "sdr_dh") out.push(`Разъём ${epName_(e)} — D-Sub высокой плотности: у операции «${o.label}» выбрана карта ${code}, для него есть SDR_DH — выберите её.`);
        });
      }
      (e.housingParts || []).filter((p) => !housingPartsAt_(e).find((x) => x.art === p.art)?.comp)
        .forEach((p) => out.push(`У разъёма ${epName_(e)} выбранной детали корпуса «${p.art}» нет в составе — выберите деталь заново.`));
    });
    // Трубки, оплётка, гофра режутся в длину — строка состава в «шт» при количестве в метрах (ТВ-40 «1,2 шт») даёт в ЭТК
    // «0,75 Шт.». Генератор не пересчитывает: единицу правят в справочнике (c5, решение координатора 17.12).
    comps().filter((c) => /^\s*шт/i.test(c.unit || "") && (isPvcText_(compText_(c)) || isCorrugatedText_(compText_(c), c) || isBraidComp_(c)
      || (SHRINK_WORD_RE_.test(compText_(c)) && !/маркир/i.test(compText_(c)))))
      .forEach((c) => out.push(`Строка состава «${c.art || c.name}» — в «${(c.unit || "").trim()}», а режется в длину (${String(c.qty ?? "").replace(".", ",")} на изделие — это метры?): в ЭТК количество будет в штуках. Единицу исправьте в справочнике состава.`));
    // Тип «ТУТ» / «ТТК» у трубки ПВХ по названию: режется и надевается как трубка ПВХ, без усадки — тип в составе неверен.
    comps().filter((c) => /^\s*(?:тут|ттк)/i.test(c.type || "") && pvcByName_(c))
      .forEach((c) => out.push(`Строка состава «${c.art || c.name}» — тип «${(c.type || "").trim()}», а по названию это трубка ПВХ: генератор надевает её как трубку ПВХ, без усадки. Исправьте тип в составе.`));
    const chosen = new Set(S.endpoints.flatMap((e) => (e.housingParts || []).map((p) => normalizeArt_(p.art))));
    // Строка-разъём, выбранная деталью корпуса, — не деталь (убрана); пара, поставленная самим генератором, — строкой проверки.
    S.endpoints.filter((e) => e.method === "solder" && e.connId).forEach((e) => {
      housingPartsOf_(e, comps(), solderConnRows_(), connRowIds_()).filter((p) => p.blocked)
        .forEach((p) => out.push(`У разъёма ${epName_(e)} деталью корпуса выбрана «${p.art}» — это разъём (строка разъёмов состава): деталью корпуса не считается, уберите её.`));
      // Правила 3: кожух D-Sub без слова о конструкции в названии считается двумя половинами — сказать это в той же строке.
      const halves = (p: { art: string; comp?: Comp | null }) => groupRules_() && dsubFamily_(e) && partSplit_(e, p) === true
        && !/половин|разъ[её]мн|split|clamshell/i.test(`${p.art} ${p.comp?.name || ""} ${p.comp?.title || ""}`);
      if (housingOn_(e)) housingPartsAt_(e).filter((p) => p.auto).forEach((p) => out.push(`Деталь корпуса «${p.art}» поставлена к разъёму ${epName_(e)} сама (${p.why})`
        + `${halves(p) ? "; считается разъёмным кожухом из двух половин — ставится после пайки" : ""} — проверьте у разъёма.`));
    });
    ambiguousHousingRows_(comps(), solderConnRows_(), chosen, connRowIds_()).forEach((c) => out.push(
      `Деталь корпуса «${c.art || c.name}» — к какому разъёму, по составу не ясно: выберите её у разъёма («Детали корпуса»), сама не ставится.`));
    return out;
  }
  /** Предупреждения ствола и бандажа (G1). */
  /** Пробные образцы резки (правила 5): карта резки велит отрезать 2–3 пробных образца из того же материала один раз на партию. Запас всей партии
   *  (строка состава в метрах за вычетом того, что идёт в изделия, — на число изделий партии) меньше двух отрезков — пробным придётся считать
   *  первый отрезок партии, а не браковать годный. Карту резки не правим (решение технолога) — говорим на проверке. Число изделий партии
   *  неизвестно — молчим: сравнить не с чем. */
  function sampleReserveWarnings_(): string[] {
    if (!sheetRules_()) return [];
    const run = partQtyGiven_();
    if (!(run > 0)) return [];
    const out: string[] = [];
    const num_ = (n: number) => String(Math.round(n * 1000) / 1000).replace(".", ",");
    const check = (comp: Comp | null, pieceMm: number, usedPieces: number, what: string) => {
      if (!comp || !(pieceMm > 0) || !/^\s*м\.?\s*$/i.test(comp.unit || "")) return;
      const piece = pieceMm / 1000, kit = qtyNum(comp);
      if (!(kit > 0)) return;
      const reserve = (kit - piece * usedPieces) * run;
      if (reserve + 1e-9 < 2 * piece) out.push(`Пробные образцы: запаса материала не хватает — «${comp.art || comp.name}»: в составе ${num_(kit)} м на изделие, в изделие идёт ${num_(piece * usedPieces)} м (${what}), партия ${run} шт — запас партии ${num_(Math.max(0, reserve))} м, а карта резки велит отрезать 2–3 пробных образца по ${num_(piece)} м. Пробным считайте первый отрезок партии либо добавьте материал в состав.`);
    };
    activeWires_().forEach((w) => check(w.compId ? getCompById(w.compId) : null, parseDecimal_(w.length) || 0, unitCount_(w), `${unitCount_(w)} отрезков`));
    trunkSlots_().forEach((t) => check(t.comp, parseDecimal_(t.len) || 0, 1, "трубка на ствол"));
    return out;
  }
  const trunkWarnings = () => (isComplex_() && newRules_() ? trunkWarnings_(trunkSlots_(), lace_(), comps(), hasTemplateCode_, sleeveWords_, laceCoverUsed_(), sheetRules_()) : []);
  /** Сторона ветвей (G2, 17.12): выбор технолога; иначе сторона с двумя и более разъёмами, когда у другой разъём один;
   *  иначе — А, как было. По прежним правилам — всегда А. */
  function branchSide_(): Side {
    if (!isComplex_() || !newRules_()) return "A";
    if (S.branchSide === "A" || S.branchSide === "B") return S.branchSide;
    return autoBranchSide_();
  }
  /** Сторона ветвей «сам» (то, что показывает форма в «Ветви — на стороне»): считаются только разъёмы с корпусом или с двумя
   *  и больше контактами. */
  function autoBranchSide_(): Side {
    const conns = (side: Side) => endpointsOnSide_(side).filter((ep) => !!ep.connId && multiContact_(ep)).length;
    return conns("A") === 1 && conns("B") >= 2 ? "B" : "A";
  }
  /** Разъём «с корпусом» (G2): сборка корпуса или два и больше контактов. Одноконтактный конец — банан, наконечник,
   *  гильза — не ветвь и не считается при выборе стороны ветвей (78 бананов КБ3 — не 78 ветвей). Распиновки нет —
   *  считается разъёмом, как было. */
  function multiContact_(ep: Endpoint): boolean {
    if (housingOn_(ep)) return true;
    const units = activeWires_().filter((w) => routedWireIdxs_(ep).includes(w.idx)).reduce((n, w) => n + endUnits_(ep, w), 0);
    // Без распиновки (контактов не насчитать) — разъём, как было; один контакт — одноконтактный конец.
    return units !== 1;
  }
  /** Разъём стороны ветвей, на ветвь которого надевают оплётку: разъём с проводами, «Оплётка ветви» не «0». */
  const braidEp_ = (ep: Endpoint) => isComplex_() && ep.side === branchSide_() && !!ep.connId
    && (braidSlots_().length > 0 || shrinkLayers_().some((layer) => !layer.trunk)) && (!newRules_() || multiContact_(ep))
    && activeWires_().some((w) => routedWireIdxs_(ep).includes(w.idx)) && (ep.braidLen ?? "").trim() !== "0";
  /** Длина оплётки ветви по умолчанию: «Длина на изделие» оплётки поровну на ветви с оплёткой; не задана — "". */
  function braidLenDefault_(slotLen?: string): string {
    const total = parseDecimal_(slotLen ?? braidSlots_()[0]?.len ?? shrinkLayers_().find((layer) => !layer.trunk)?.len ?? "");
    const n = S.endpoints.filter(braidEp_).length;
    return total > 0 && n > 0 ? String(Math.round(total / n)) : "";
  }
  /** Отрезок оплётки ветви: свой у разъёма, иначе поровну от длины на изделие. */
  const braidLenOf_ = (ep: Endpoint, slotLen?: string) => (ep.braidLen || "").trim().replace(",", ".") || braidLenDefault_(slotLen);

  /** Надеть и усадить слой-термоусадку (G2): ТУТ на ветвь или на ствол. Нормы INS_TUT / HEAT_* — на короткий отрезок у
   *  пайки, не на трубку по всей ветви: время не берётся («норма не задана — поставьте»). */
  function shrinkLayerOps_(comp: Comp, len: string, key: string, onWhere: string, heatWhere: string, branch: string): OpSpec[] {
    const art = comp.art || comp.name || "", name = comp.name || art, kind = tubeKind_(comp);
    const mmText = len ? `, ${len.replace(".", ",")} мм` : "";
    const long = tutLong_(), mmLen = lengthUsable_(len) ? len.trim().replace(",", ".") : "";
    return [
      { type: "insTut", opKey: `layerOn${key}`, tmplHint: long ? TUT_LONG_CODE_ : "INS_TUT", cat: "Монтаж", harness: true, tutCount: 1, tutArt: art, tutName: name,
        // Длинная карта считает время от длины слоя (`tubeLen`, мм); короткая INS_TUT — норма на отрезок у пайки, не на слой.
        ...(long && mmLen ? { tubeLen: mmLen } : { noNorm: true }), branch, shrinkMaterials: [{ art, name }], label: `Надеть ${kind} ${onWhere} — ${art}${mmText}` },
      { type: "heatTut", opKey: `layerHeat${key}`, tmplHint: long ? layerHeatCard_(isGlueSleeve_(comp)) : isGlueSleeve_(comp) ? "HEAT_TTK_short" : "HEAT_TYT_short", cat: "Усадка", harness: true,
        tutCount: 1, tutArt: art, tutName: name, ...(long && mmLen ? { tubeLen: mmLen } : { noNorm: true }), branch, shrinkMaterials: [{ art, name }], label: `Усадка ${kind} ${heatWhere} — ${art}` },
    ];
  }

  /** Схема ПФ, которую построил последний вызов списка операций «Сложной сборки». */
  let graph_: PfGraph | null = null;
  /** ТУТ на чашки: длины отрезков по трубке (id строки состава) — последний список операций. */
  let cupLens_ = new Map<string, string[]>();
  /** ТУТ поверх бандажа: сколько мм той же трубки на изделие берут другие операции (последняя схема ПФ). */
  let laceCoverUsedMm_ = 0;
  /** Остаток строки ТУТ под бандаж — по схеме ПФ текущей формы. */
  const laceCoverUsed_ = () => { if (isComplex_() && lace_()) getActiveOps(); return laceCoverUsedMm_; };

  /** «Сложная сборка» (владелец 16.10): генератор сам режет жгут на ПФ и ставит операции в порядке схемы.
   *  1. Источники — ПФ-комплекты: каждая партия резки (обжим при резке зачищает и концы под сростки), хвосты «сросток →
   *     облуженный конец» (CUT_WIRE+2strip+tin), одна резка всех трубок, одна резка оплётки (отрезок на ветвь), печать и
   *     резка маркировки.
   *  2. Ветви — разъём стороны А с трубкой, оплёткой, маркировкой или свитой парой: монтаж контактов в разъём → свивка своей пары → надеть
   *     оплётку → надеть ТТК → надеть маркировку → усадка ТТК на разъёме → усадка маркировки.
   *  3. Группы сростков — сростки, провода которых приходят с одних и тех же разъёмов стороны А: свивка пар с разных
   *     разъёмов → сросток → трубка на готовый сросток → усадка (владелец 17.10).
   *  4. «ТУТ на месте Б» (владелец 17.10) — есть термоусадка на жгут: сростки и ветви прямо на сторону В → надеть её по КД
   *     → усадка. Нет её — нет и ПФ.
   *  5. Изделие — прочие трубки на ствол → усадка → разъёмы стороны В (и разъёмы А без ветви) → остальное.
   *  Стрелки — что идёт из ПФ в ПФ на одно изделие («НВ4 0,5 красный, черный — 2 шт», «ТТК 8/2 — 1 шт», «Оплётка XP-3
   *  120 мм — 1 шт», «Маркировка «5» — 1 шт»; из ветви и группы — их имя): сервер строит по ним «Вход» первой операции ПФ. */
  function complexGraph_(generic: OpSpec[]): OpSpec[] {
    const active = activeWires_();
    const wireOf = (idx: number) => active.find((w) => w.idx === idx) || null;
    const artOf = (c: Comp | null) => (c ? c.art || c.name || "" : "");
    const short = (art: string) => { const m = /^(.*?\d+(?:[.,]\d+)?\s*\/\s*\d+(?:[.,]\d+)?)/.exec(art); return m ? m[1].replace(/\s+/g, " ").trim() : art; };
    const mm = (len: string) => (len ? `${len.replace(".", ",")} мм` : "? мм");
    const FINAL = "pf-final", TUBES = "pf-tubes", BRAID = "pf-braid", MARK = "pf-mark", HS = "pf-hs", WMP = "pf-wmprint", WM = "pf-wiremark";
    const epKey = (ep: Endpoint) => `pf-${ep.side}${endpointOrdinal_(ep)}`;
    // Разъёмы по КД — X1, X2… подряд: сначала сторона А, потом В (владелец 16.10, 713К.4: ветви X1–X4, «А и В — X4→X6»).
    const xOrder = [...endpointsOnSide_("A"), ...endpointsOnSide_("B")];
    const xKey = (ep: Endpoint) => `X${xOrder.findIndex((e) => e.id === ep.id) + 1}`;
    /** Обозначение разъёма по чертежу («X8»), если оно задано, иначе номер по порядку «X9» (b2, 17.12). */
    // Новые правила (17.12): разъём с обозначением по чертежу — им; без обозначения — номер по порядку, но не занятый чужим
    // обозначением (1462: «X2» у А1 и номер «X2» у неподписанного А2 — два разъёма с одним именем): следующий свободный.
    const xNames = new Map<string, string>();
    if (newRules_()) {
      const taken = new Set(xOrder.map(designationOf_).filter(Boolean).map((d) => d.toLowerCase()));
      xOrder.forEach((ep, i) => {
        const own = designationOf_(ep);
        if (own) { xNames.set(ep.id, own); return; }
        let n = i + 1;
        while (taken.has(`x${n}`)) n++;
        taken.add(`x${n}`);
        xNames.set(ep.id, `X${n}`);
      });
    }
    const xDes = (ep: Endpoint) => xNames.get(ep.id) || xKey(ep);
    // Правила 5: список разъёмов в названии резки — диапазоном без повторов («X1…X10», «X7, X1…X8»), не перечнем всех концов.
    const xList = (eps: Array<Endpoint | null | undefined>) => {
      const names = xOrder.filter((e) => eps.some((x) => x && x.id === e.id)).map(xDes);
      return sheetRules_() ? rangeText_([...new Set(names)]) : names.join(", ");
    };

    // ── Сростки: группы по разъёмам стороны А, с которых приходят их провода ──
    const sizes = spliceSizes_();
    const all = S.splices || [];
    const drawn = all.filter((s) => s.ends.length >= 2).slice(0, sizes.length);
    const rest = sizes.length - drawn.length;
    const groupKey = (s: Splice) => {
      const ids = (side: Side) => [...new Set(s.ends.flatMap((e) => {
        const w = wireOf(e.idx);
        const other: Side = e.side === "A" ? "B" : "A";
        const ep = w ? unitEndpoint_(w, e.unit, other) : null;
        return ep && ep.side === side ? [ep.id] : [];
      }))].sort();
      const a = ids("A"), b = ids("B");
      return a.length ? `A:${a.join(",")}` : b.length ? `B:${b.join(",")}` : `S:${s.id}`;
    };
    const keyOf = new Map(drawn.map((s) => [s.id, groupKey(s)]));
    // Провод между двумя сростками разных групп — группы сливаются (один ПФ).
    const spliceOfEnd = (idx: number, unit: number, side: Side) => drawn.find((s) => s.ends.some((e) => e.idx === idx && e.unit === unit && e.side === side)) || null;
    active.forEach((w) => {
      for (let k = 0; k < unitCount_(w); k++) {
        const a = spliceOfEnd(w.idx, k, "A"), b = spliceOfEnd(w.idx, k, "B");
        if (!a || !b) continue;
        const ka = keyOf.get(a.id)!, kb = keyOf.get(b.id)!;
        if (ka !== kb) keyOf.forEach((value, id) => { if (value === kb) keyOf.set(id, ka); });
      }
    });
    const groupKeys = [...new Set(drawn.map((s) => keyOf.get(s.id)!))];
    const verb = { solder: "Пайка", sleeve: "Опрессовка", band: "Ленточный обжим", ultrasonic: "Сварка" }[splMethod_()];
    type Group = { key: string; splices: Splice[]; rest: number; names: string; name: string };
    const groups: Group[] = groupKeys.map((key, i) => {
      const splices = drawn.filter((s) => keyOf.get(s.id) === key);
      const names = splices.map((s) => spliceName(S, s)).join(", ");
      return { key: `pf-spl${i + 1}`, splices, rest: 0, names, name: `${verb} ${names}` };
    });
    if (rest > 0) groups.push({ key: `pf-spl${groups.length + 1}`, splices: [], rest, names: "", name: drawn.length ? `${verb} остальных сростков` : `${verb} сростков` });
    const groupOfEnd = (idx: number, unit: number, side: Side) => {
      const s = spliceOfEnd(idx, unit, side);
      return s ? groups.find((g) => g.splices.includes(s)) || null : null;
    };

    // ── Свивка: пара внутри ветви (с одного разъёма А в сростки) — в ветви, пара с разных разъёмов — в группе сростков,
    //    пара до разъёмов стороны В — в изделии, там, где её ставит генератор (после опрессовки В, до монтажа В) ──
    const twistSets = !S.twist.enabled || !getTwistSelectionCount() ? []
      : S.twist.mode === "pairs" ? getTwistPairs() : [twistWireIndices_()];
    const twistAt = new Map<string, number>(); // "ep:<id>" | ключ группы | FINAL → пар
    // Свои пары каждой свивки (владелец 17.10: «Свивка X2 «I3» — 1 пара» несла в ЭТК обе пары формы) — номера проводов.
    const twistPairsAt = new Map<string, number[][]>();
    const addPairs = (at: string, list: number[][]) => {
      const own = twistPairsAt.get(at) || [];
      list.forEach((p) => { if (!own.some((x) => x.join() === p.join())) own.push(p); });
      twistPairsAt.set(at, own);
    };
    twistSets.forEach((positions) => {
      const ws = positions.map((i) => active[i]).filter((w): w is WireEntry => !!w);
      if (ws.length < 2) return;
      const n = Math.min(...ws.map(unitCount_));
      for (let k = 0; k < n; k++) {
        const eps = ws.map((w) => unitEndpoint_(w, k, "A"));
        let at = FINAL;
        if (eps[0] && eps.every((ep) => ep === eps[0]) && ws.every((w) => endJoined(S, w.idx, k, "B"))) at = `ep:${eps[0].id}`;
        else {
          const hit = [...new Set(ws.flatMap((w) => (["A", "B"] as Side[]).map((side) => groupOfEnd(w.idx, k, side)?.key).filter(Boolean)))];
          if (hit.length === 1) at = hit[0]!;
        }
        twistAt.set(at, (twistAt.get(at) || 0) + 1);
        addPairs(at, [positions]);
      }
    });

    // ── Маркировка-трубки: к разъёму по «Что маркируем» («Разъём 5 (SMR-02V-B)») ──
    const markTubes = S.mark ? markTubeSplit(S.markRows || [], comps(), { tubeMm: kdMarkTubeMm_, tubeName: kdMarkTubeName_ }).tubes : [];
    const epOfTarget = (raw: string) => {
      return markEp_(raw.trim());
    };
    /** Перечень меток в названии операции: до правил 5 — все по одной в кавычках; с ними — «N шт: X7, X1…X8, …» (список в 79 меток
     *  не лезет в заголовок, полный перечень — таблица меток операции). */
    const markList_ = (list: Array<{ text?: string; target?: string }>) => sheetRules_()
      ? `${list.length} ${pluralRu(list.length, "метка", "метки", "меток")}: ${rangeText_(list.map((m) => m.text || m.target || ""))}`
      : list.map((m) => `«${m.text || m.target}»`).join(", ");
    const markEp = (t: MarkTube) => epOfTarget(t.spec.target);
    const sleeves = sleeveItems_();
    // Термоусадка на жгут — свой ПФ «ТУТ на месте Б» перед разъёмами стороны В (владелец 17.10); нет её — нет и ПФ.
    const hsOn = sleeves.harness.some((x) => x.cnt > 0);

    // ── Ветви стороны А ──
    // Правила 5: при рукаве на ствол и бандаже многоконтактный разъём стороны ветвей — своя ветвь («Ветвь X7»): пайка, усадка ТУТ на чашках и
    // сборка корпуса идут сразу, а трубку на ствол надевают со свободного конца, на уже собранный разъём (иначе в изделии они шли
    // после пайки штекеров, а корпус — после заливки).
    // Условие названо прямо: у другой стороны есть подключённые концы, и все — одноконтактные паяные штекеры без деталей корпуса, что надеваются
    // на кабель: их монтируют после трубки, на свободном конце ничего нет и трубка проходит. Нет концов, обжатые контакты, детали корпуса или
    // многоконтактные разъёмы — прежний порядок.
    const otherSide: Side = branchSide_() === "A" ? "B" : "A";
    const otherEnds = endpointsOnSide_(otherSide).filter((e) => !!e.connId);
    const trunkBranch = sheetRules_() && (trunkSlots_().length > 0 || shrinkLayers_().some((layer) => layer.trunk) || !!lace_())
      && otherEnds.length > 0 && otherEnds.every((e) => !multiContact_(e) && e.method === "solder" && !housingOn_(e));
    const branchEps = endpointsOnSide_(branchSide_()).filter((ep) => !!ep.connId && (!newRules_() || multiContact_(ep)) && (!!shrinkOf_(ep) || braidEp_(ep) || twistAt.has(`ep:${ep.id}`)
      || markTubes.some((t) => markEp(t) === ep) || trunkBranch));
    // Разъёмы без ветвей (владелец 26.10, 708К.5 КБ1: «слишком много операций в куче»): у жгута со сростками и двумя и более разъёмами
    // каждый разъём — свой ПФ «Разъём X собран» (обжим, монтаж, своя усадка и метки), как ветвь; в изделии остаётся сборка: метки на
    // изделии, лента или оплётка на ствол, контроль. Не трогаем жгут с ветвями (схема уже по ветвям), с термоусадкой на жгут (трубку
    // надевают на ствол до разъёмов — они остаются за ней в изделии), со свивкой в изделии и с хвостами/жилами под разделку (их порядок
    // до монтажа разъёмов задан раньше: tcGenTwistOrder, tcGenMulticoreCrimpOrder).
    const connEps = [...endpointsOnSide_("A"), ...endpointsOnSide_("B")].filter((ep) => !!ep.connId);
    const bareTwist = [...twistAt.keys()].some((at) => at === FINAL || (at.startsWith("ep:") && !connEps.some((ep) => `ep:${ep.id}` === at)));
    // Метка без разъёма (10.12, G09) надевается в изделии до монтажа разъёмов — разъёмы тогда не собираются заранее своими ПФ.
    const looseMarks = markTubes.some((t) => !markEp(t));
    // Рукав на ствол или бандаж (G1, правила 17.12) — как трубка на жгут: трубку на ствол надевают со свободного конца, до
    // монтажа разъёмов — разъёмы тогда не собираются заранее своими ПФ.
    const trunkSleeve = trunkSlots_().length > 0 || shrinkLayers_().some((layer) => layer.trunk) || !!lace_();
    const connBlocks = !branchEps.length && !hsOn && !trunkSleeve && !looseMarks && groups.length > 0 && connEps.length >= 2 && !bareTwist
      && !generic.some((o) => o.opKey === "stripTail" || o.opKey === "tinTail" || !!o.lugEnds || o.opKey.startsWith("stripLug") || o.type === "foldCore" || (o.type === "endCap" && !o.side)) ? connEps : [];
    const branches = connBlocks.length ? connBlocks : branchEps;
    // Свой ПФ — только когда под трубку сходятся ветви или сростки. У простой сборки (концы с разъёмами или наконечниками, ветвей
    // и сростков нет) трубку надевают до пайки и обжима концов, усадка — после, без отдельного полуфабриката (владелец 25.10,
    // 663К.3 КБ1: «ТУТ на месте Б» шёл ПФ раньше наконечников).
    const hsPf = hsOn && (branchEps.length > 0 || groups.length > 0);
    // Пара на разъёме без ветви (терминал без корпуса) — свивка в изделии.
    [...twistAt.keys()].forEach((at) => {
      if (!at.startsWith("ep:") || branches.some((ep) => `ep:${ep.id}` === at)) return;
      twistAt.set(FINAL, (twistAt.get(FINAL) || 0) + twistAt.get(at)!);
      twistAt.delete(at);
      addPairs(FINAL, twistPairsAt.get(at) || []);
      twistPairsAt.delete(at);
    });
    const branchOf = (ep: Endpoint | null) => (ep && branches.includes(ep) ? ep : null);
    const blockOfEp = (ep: Endpoint | null) => (branchOf(ep) ? epKey(ep!) : FINAL);
    const markBlock = (t: MarkTube) => blockOfEp(markEp(t));
    const markTitle = (t: MarkTube) => `«${t.spec.text || t.spec.target}»`;
    /** «X2 «I3»»: разъём по КД и его надпись — текст его маркировки, иначе подпись разъёма, если она не обозначение
     *  (713К.4 КБ1: подписи разъёмов «X1»…«X4» давали «Ветвь X1 «X1»», владелец 17.10). Разъём по КД — обозначение по
     *  чертежу, если оно задано, иначе номер по порядку (b2, 17.12: было «X9 «X8»» — два номера одного разъёма). */
    const xTag = (ep: Endpoint) => {
      const own = (ep.label || "").trim();
      const des = xDes(ep);
      if (!newRules_()) {
        const old = markTubes.find((t) => markEp(t) === ep && t.spec.text)?.spec.text || (own !== xKey(ep) ? own : "");
        return old ? `${xKey(ep)} «${old}»` : xKey(ep);
      }
      const label = markTubes.find((t) => markEp(t) === ep && t.spec.text)?.spec.text || (own && own !== des && !designationOf_(ep) ? own : "");
      return label && label !== des ? `${des} «${label}»` : des;
    };

    // ── Операции генератора: что остаётся как есть и куда ──
    const epOfOp = (o: OpSpec) => (o.epId ? epById_(o.epId) : o.side && o.ord ? endpointsOnSide_(o.side)[o.ord - 1] || null : null);
    const solderEp = S.endpoints.find((e) => e.method === "solder" && !e.tutOff && !!e.connId) || null;
    const finalTwist = twistAt.get(FINAL) || 0;
    // Метки по КД, что не трубки из состава (хлястики, бирки): печать — в ПФ «Маркировка», монтаж — своей операцией на месте метки
    // (владелец 26.10, 708К.5: «а где одевание» — метки печатались, но нигде не навешивались).
    const insMarkKd = generic.find((o) => o.opKey === "insMark" && (o.marks || []).some((m) => "target" in m && (m.text || m.target))) || null;
    const restMarks = ((insMarkKd?.marks || []) as MarkSpec[]);
    const markInstalls = (blockKey: string, blockName: string): OpSpec[] => {
      const own = restMarks.filter((m) => blockOfEp(epOfTarget(m.target)) === blockKey);
      if (!own.length) return [];
      const hint = ["INS_MARK", "INS_MARK_HARNESS"].find(hasTemplateCode_);
      return [{ type: "insMark", opKey: blockKey === FINAL ? "insMark" : `insMark${blockKey.slice(3)}`, cat: hint ? "Монтаж маркировки" : "Монтаж", ...(hint ? { tmplHint: hint } : {}),
        markPhase: "install", marks: own, branch: blockKey === FINAL ? "на изделие" : blockName,
        label: `Монтаж маркировки ${blockKey === FINAL ? "на изделие" : blockName} — ${markList_(own)}` }];
    };
    const rebuilt = (o: OpSpec) => o === insMarkKd || o.type === "cutTut"
      || ["insSleeves", "onMark", "heatMark", "onWireMark", "heatWireMark", "onWireMarkCover", "heatWireMarkCover", "insSpl", "heatSpl", "splice", "stripSpl"].includes(o.opKey)
      || (o.opKey === "twist" && !finalTwist)
      || (o.type === "insWrap" && !!o.wrapKind && o.wrapKind !== "tape")
      || (o.type === "heatTut" && /^heatShr/.test(o.opKey) && !!branchOf(epOfOp(o)));
    const prepKeys = (o: OpSpec) => o.type === "foldCore" || (o.type === "endCap" && !o.side) || o.opKey === "stripTail" || o.opKey === "tinTail"
      || !!o.lugEnds || o.opKey.startsWith("stripLug");
    const cutOps = generic.filter((o) => /^cutWire/.test(o.type));
    const blockOf = (o: OpSpec): string => {
      // Усадка ТУТ по сторонам (правила 3: heatTutA / heatTutB) — туда же, куда общая усадка.
      if (o.opKey === "insTut" || /^heatTut[AB]?$/.test(o.opKey)) return blockOfEp(solderEp);
      const ep = epOfOp(o);
      return ep ? blockOfEp(ep) : FINAL;
    };
    // Свивка изделия — не все пары формы (часть свита в ветвях и группах сростков): своё число пар.
    const total = [...twistAt.values()].reduce((n, x) => n + x, 0);
    // «Монтаж контактов в разъём X2 «I3» — SMR-02V-B»: разъём — по КД, как в названиях ПФ.
    const mounted = (o: OpSpec): OpSpec => {
      const ep = o.type === "insTerm" ? epOfOp(o) : null;
      const m = ep ? /^Монтаж в разъём .+? — (.*)$/.exec(o.label) : null;
      return m ? { ...o, label: `Монтаж контактов в разъём ${xTag(ep!)} — ${m[1]}` } : o;
    };
    const kept = generic.filter((o) => !/^cutWire/.test(o.type) && !rebuilt(o))
      .map((o) => mounted(o.opKey === "twist"
        ? { ...o, ...(finalTwist < total ? { units: finalTwist } : {}), twistPairs: twistPairsAt.get(FINAL) || [] } : o));

    /** Имя ПФ партии резки: что делает станок и на какие разъёмы по КД («Резка + обжим SYM, зачистка — X1, X2»,
     *  «Резка + обжим А и В — X4→X6», «Резка хвостов + лужение»). */
    const cutName = (o: OpSpec): string => {
      const eps = (ids: string[] | undefined, id: string | undefined) => (ids?.length ? ids : id ? [id] : []).map((x) => epById_(x));
      if (o.type === "cutWireCrimp" && o.crimpEpIdB) return `Резка + обжим ${bothRu_()} — ${xList(eps(o.crimpEpIds, o.crimpEpId))}→${xList(eps(o.crimpEpIdsB, o.crimpEpIdB))}`;
      if (o.type === "cutWireCrimp") {
        const other = o.side === "A" ? o.strip?.b : o.strip?.a;
        const ends = xList(eps(o.crimpEpIds, o.crimpEpId));
        return `Резка + обжим ${termShort_(o.crimpTerms || "")}${o.tin ? ", лужение" : other ? ", зачистка" : ""}${ends ? ` — ${ends}` : ""}`;
      }
      if (o.type === "cutWireStrip" && o.tin) return "Резка хвостов + лужение";
      const ends = xList((o.cutUnits || []).flatMap(([idx, k]) => { const w = wireOf(idx); return w ? [unitEndpoint_(w, k, "A"), unitEndpoint_(w, k, "B")] : []; }));
      return `${o.type === "cutWire" ? "Резка проводов" : "Резка + зачистка"}${ends ? ` — ${ends}` : ""}`;
    };

    // ── Стрелки ──
    const edgeItems =new Map<string, Map<string, number>>(); // "from>to" → подпись → штук (0 — без числа)
    const link = (from: string, to: string, item = "", count = 0) => {
      if (from === to) return;
      const id = `${from}>${to}`;
      const items = edgeItems.get(id) || new Map<string, number>();
      if (item) items.set(item, (items.get(item) || 0) + count);
      edgeItems.set(id, items);
    };
    const level = (key: string) => (key === FINAL ? 4 : key.startsWith("pf-spl") ? 3 : 2);
    const names = new Map<string, string>();
    branches.forEach((ep) => names.set(epKey(ep), connBlocks.length ? `Разъём ${xTag(ep)} собран` : `Ветвь ${xTag(ep)}, сторона ${endRu_(ep.side)}`));
    groups.forEach((g) => names.set(g.key, g.name));
    const endBlock = (w: WireEntry, k: number, side: Side): string | null => {
      const join = isComplex_() ? endJoined(S, w.idx, k, side) : null;
      if (join === "splice") return groupOfEnd(w.idx, k, side)?.key ?? (groups.find((g) => g.rest)?.key || null);
      if (join === "tail") return null;
      const ep = unitEndpoint_(w, k, side);
      return ep ? blockOfEp(ep) : null;
    };
    const flows: Array<{ from: string; to: string; art: string }> = [];
    // Маркировка проводов (26.10): провод с метками идёт из резки в свой ПФ «Провода с маркировкой», оттуда — дальше по цепочке.
    const wmCut = generic.find((o) => o.opKey === "cutWireMark");
    // Надеть и усадить метку и прозрачную трубку поверх неё (владелец 20.11) — в ПФ «Провода с маркировкой», по порядку генератора.
    const wmOps = generic.filter((o) => ["onWireMark", "onWireMarkCover", "heatWireMark", "heatWireMarkCover"].includes(o.opKey));
    const wmKeys = new Set(wmCut ? wireMarkList_().rows.map((r) => r.key) : []);
    cutOps.forEach((op) => (op.cutUnits || []).forEach(([idx, k]) => {
      const w = wireOf(idx);
      if (!w) return;
      const chain = [...new Set([endBlock(w, k, "A"), endBlock(w, k, "B")].filter((x): x is string => !!x))].sort((a, b) => level(a) - level(b));
      if (!chain.length) chain.push(FINAL);
      const art = artOf(getCompById(w.compId)) || "провод";
      if (wmKeys.has(wireMarkKey(idx, k))) {
        flows.push({ from: `pf-${op.opKey}`, to: WM, art });
        link(WM, chain[0], art, 1);
        chain.slice(1).forEach((to, i) => link(chain[i], to, names.get(chain[i]) || ""));
        return;
      }
      flows.push({ from: `pf-${op.opKey}`, to: chain[0], art });
      chain.slice(1).forEach((to, i) => link(chain[i], to, names.get(chain[i]) || ""));
    }));
    flows.forEach((f) => link(f.from, f.to, f.art, 1));

    // ── 1. Резка трубок: одна операция на все отрезки ТТК / ТУТ ──
    type Piece = { art: string; name: string; len: string; count: number; to: string; glue?: boolean };
    const tubes: Piece[] = [];
    const tubeOf = (c: Comp) => ({ art: c.art || c.name || "", name: c.name || c.art || "", glue: isGlueSleeve_(c) });
    sleeves.conn.forEach((x) => tubes.push({ ...tubeOf(x.comp), len: x.len, count: 1, to: blockOfEp(x.ep) }));
    sleeves.jacket.forEach((x) => tubes.push({ ...tubeOf(x.comp), len: x.len, count: x.count, to: FINAL }));
    sleeves.harness.forEach((x) => tubes.push({ ...tubeOf(x.comp), len: x.len, count: x.cnt, to: hsPf ? HS : FINAL }));
    // Слои-термоусадки (G2): отрезок на каждую ветвь (свой у разъёма или поровну) и отрезок на ствол — с прочими трубками.
    const shrinkLayers = shrinkLayers_();
    shrinkLayers.forEach((layer) => {
      if (layer.trunk) tubes.push({ ...tubeOf(layer.comp), len: layer.len, count: 1, to: FINAL });
      else branches.filter(braidEp_).forEach((ep) => tubes.push({ ...tubeOf(layer.comp), len: braidLenOf_(ep, layer.len), count: 1, to: epKey(ep) }));
    });
    const splTube = spliceTube_();
    if (splTube) groups.forEach((g) => tubes.push({ ...tubeOf(splTube.comp), len: splTube.len, count: g.splices.filter((s) => !explicitSpliceTube_(s.id)).length + g.rest, to: g.key }));
    // ТУТ на чашки разных разъёмов разными трубками (b6, 17.12) — отрезки по трубкам (`tutParts`); одна трубка — как раньше.
    generic.filter((o) => o.opKey === "cutCap" || o.opKey === "cutTut").forEach((o) => (o.opKey === "cutTut" && o.tutParts
      ? o.tutParts.map((p) => ({ art: p.art, name: p.name || p.art, len: p.len, count: p.count }))
      : (o.tutSegs || []).map((seg) => ({ art: o.tutArt || "", name: o.tutName || o.tutArt || "", len: seg.len, count: seg.count })))
      .forEach((piece) => tubes.push({ ...piece, to: o.opKey === "cutCap" ? FINAL : blockOfEp(solderEp) })));
    // ТУТ поверх нитяного бандажа (G1) режется с прочими трубками и идёт в изделие: её надевает лист бандажа. Длина по
    // умолчанию — остаток строки состава за вычетом отрезков той же трубки в других операциях.
    const coverTut = lace_() ? laceTut_(comps(), lace_()!).comp : null;
    laceCoverUsedMm_ = coverTut ? tubes.filter((p) => normalizeArt_(p.art) === normalizeArt_(coverTut.art || coverTut.name || ""))
      .reduce((sum, p) => sum + p.count * (parseDecimal_(p.len) || 0), 0) : 0;
    laceTutPieces_(lace_(), comps(), laceCoverUsedMm_).forEach((piece) => tubes.push({ ...piece, to: FINAL }));
    const sources: OpSpec[] = cutOps.map((o) => ({ ...o, pf: `pf-${o.opKey}` }));
    const parts = (list: Piece[]) => {
      const out: Array<{ art: string; name: string; count: number; len: string }> = [];
      list.forEach((p) => { const same = out.find((x) => x.art === p.art && x.len === p.len); if (same) same.count += p.count; else out.push({ art: p.art, name: p.name, count: p.count, len: p.len }); });
      return out;
    };
    const segsOf = (list: Array<{ len: string; count: number }>) => {
      const out: Array<{ len: string; count: number }> = [];
      list.forEach((p) => { const same = out.find((x) => x.len === p.len); if (same) same.count += p.count; else out.push({ len: p.len, count: p.count }); });
      return out;
    };
    const tubeList = tubes.filter((p) => p.count > 0);
    if (tubeList.length) {
      const own = parts(tubeList);
      const one = own.every((p) => p.art === own[0].art) ? own[0] : null;
      sources.push({ type: "cutTut", opKey: "cutTubes", tmplHint: "CUT_TUT_short", cat: "Резка", pf: TUBES,
        label: `Резка трубок — ${own.map((p) => `${short(p.art)} ${p.count}×${mm(p.len)}`).join(", ")}`,
        tutArt: one ? one.art : "", tutName: one ? one.name : "", tutCount: own.reduce((n, p) => n + p.count, 0), tutSegs: segsOf(own), tutParts: own });
      tubeList.forEach((p) => link(TUBES, p.to, short(p.art), p.count));
    }
    // Прозрачная трубка поверх маркировки проводов (владелец 20.11) режется с прочими трубками (ОБ.018) — своей операцией: её
    // ключ узнаёт сервер (etk_builder MARK_COVER_KEYS); отрезки идут в «Провода с маркировкой».
    const coverCut = generic.find((o) => o.opKey === "cutWireMarkCover");
    if (coverCut) {
      sources.push({ ...coverCut, pf: TUBES });
      link(TUBES, WM, `${coverCut.tutName || coverCut.tutArt || "Прозрачная трубка"} ${mm(coverCut.tutParts?.[0]?.len || "")}`, coverCut.tutCount || 0);
    }
    // ── 1. Резка оплётки: отрезок на каждую ветвь ──
    const braids = braidSlots_();
    const braided = branches.filter(braidEp_);
    // Рукава на ствол (G1): отрезок длины по чертежу на изделие — в той же резке своего вида, идёт в изделие.
    const trunks = trunkSlots_();
    // Каждый вид рукава — своя резка: оплётка горячим ножом (CUT_NEYLON), трубка ПВХ и гофра — без оплавления (SLEEVE_KINDS_).
    const sleeveKinds = [...new Set([...(braided.length ? braids : []).map((slot) => slot.kind), ...trunks.map((t) => t.kind)])];
    if ((braids.length && braided.length) || trunks.length) sleeveKinds.forEach((kind) => {
      const own_ = (braided.length ? braids : []).filter((slot) => slot.kind === kind), words = SLEEVE_KINDS_[kind];
      const ownTrunks = trunks.filter((t) => t.kind === kind);
      const pieces: Piece[] = [...own_.flatMap((slot) => braided.map((ep) => ({ ...tubeOf(slot.comp), len: braidLenOf_(ep, slot.len), count: 1, to: epKey(ep) }))),
        ...ownTrunks.map((t) => ({ ...tubeOf(t.comp), len: t.len, count: 1, to: FINAL }))];
      const own = parts(pieces);
      const one = own.every((p) => p.art === own[0].art) ? own[0] : null;
      // Та же трубка на ветвях и на стволе — в названии резки один раз (без ствола — как было, байт в байт).
      const arts0 = [...own_.map((s) => artOf(s.comp)), ...ownTrunks.map((t) => artOf(t.comp))];
      const arts = ownTrunks.length ? [...new Set(arts0)] : arts0;
      const where = [...(own_.length ? braided.map((ep) => `${xTag(ep)} ${mm(braidLenOf_(ep, own_[0].len))}`) : []), ...ownTrunks.map((t) => `ствол ${mm(t.len)}`)];
      sources.push({ type: "cutTut", opKey: kind === "braid" ? "cutBraid" : kind === "tube" ? "cutPvcTube" : "cutCorrugated",
        tmplHint: kind === "braid" ? BRAID_CUT_CODE_ : words.cut, cat: "Резка", pf: BRAID, wrapKind: kind,
        label: `Резка ${sleeveWord_(kind, "cut", arts)} ${arts.map((art) => sleeveArt_(kind, art)).join(", ")} — ${where.join(", ")}`,
        tutArt: one ? one.art : "", tutName: one ? one.name : "", tutCount: pieces.length, tutSegs: segsOf(own), tutParts: own });
      pieces.forEach((p) => link(BRAID, p.to, `${sleeveWord_(kind, "noun", [p.art])} ${sleeveArt_(kind, p.art)} ${mm(p.len)}`, 1));
    });
    // ── 1. Печать и резка маркировки ──
    const markCut = generic.find((o) => o.opKey === "cutMark");
    if (markCut) {
      sources.push({ ...markCut, pf: MARK });
      markTubes.filter((t) => !t.printedMm).forEach((t) => link(MARK, markBlock(t), `Маркировка ${markTitle(t)}`, t.spec.qty));
    }

    if (restMarks.length) {
      const printHint = ["INS_MARK_AUTO"].find(hasTemplateCode_);
      sources.push({ type: "insMark", opKey: "printMarks", cat: printHint ? "Монтаж маркировки" : "Монтаж", ...(printHint ? { tmplHint: printHint } : {}),
        markPhase: "print", marks: restMarks, branch: "печать", pf: MARK,
        label: `Печать маркировки — ${markList_(restMarks)}` });
      restMarks.forEach((m) => link(MARK, blockOfEp(epOfTarget(m.target)), `Маркировка «${m.text || m.target}»`, m.qty));
    }

    if (wmCut) {
      sources.push({ ...wmCut, pf: WMP });
      link(WMP, WM, "Маркировка проводов", wmCut.tutCount || 0);
    }
    // Метки по КД на трубке TP80E (владелец 07.12) печатает тот же принтер — в том же ПФ, что маркировку проводов; отрезки идут
    // туда, где их надевают.
    const kdPrint = generic.find((o) => o.opKey === KD_PRINT_KEY);
    if (kdPrint) {
      sources.push({ ...kdPrint, pf: WMP });
      markTubes.filter((t) => !!t.printedMm).forEach((t) => link(WMP, markBlock(t), `Маркировка ${markTitle(t)}`, t.spec.qty));
    }

    // ── 2. Ветви ──
    // Порядок ветви (владелец 16.10, 17.10): монтаж контактов в разъём → свивка своей пары → надеть оплётку → надеть ТТК → надеть
    // маркировку → усадка ТТК на разъёме → усадка маркировки. Каждая — своя операция со своей картой;
    // детали корпуса паяльного разъёма надеваются до пайки — первыми.
    const branchOps: OpSpec[] = branches.flatMap((ep) => {
      const key = epKey(ep), side = ep.side, ord = endpointOrdinal_(ep), name = xTag(ep);
      const shrink = sleeves.conn.find((x) => x.ep === ep) || null;
      const marks = markTubes.filter((t) => markEp(t) === ep);
      const marked = marks.map(markTitle).join(", ");
      const markCount = marks.reduce((n, t) => n + t.spec.qty, 0);
      const out: OpSpec[] = [];
      if (sleeves.housings.includes(ep)) {
        out.push({ type: "insTut", opKey: `onHousing${side}${ord}`, tmplHint: "INS_TUT", cat: "Монтаж", harness: true, side, ord, tutCount: 1,
          branch: name, label: `Надеть детали корпуса ${name}` });
      }
      out.push(...kept.filter((o) => blockOf(o) === key));
      const pairs = twistAt.get(`ep:${ep.id}`) || 0;
      if (pairs) out.push({ type: "twist", opKey: `twist${side}${ord}`, cat: "Свивка", units: pairs, side, ord, branch: name,
        twistPairs: twistPairsAt.get(`ep:${ep.id}`) || [],
        label: `Свивка ${name} — ${pairs} ${pluralRu(pairs, "пара", "пары", "пар")}` });
      if (braided.includes(ep)) braids.forEach((slot, i) => {
        const len = braidLenOf_(ep, slot.len);
        out.push({ type: "insWrap", opKey: `braid${side}${ord}${i ? i + 1 : ""}`, tmplHint: sleeveOnCard_(slot.kind), cat: "Монтаж", wrapKind: slot.kind, wrapCut: true, ...longNoNorm_(sleeveOnCard_(slot.kind), len),
          wrapArt: artOf(slot.comp), wrapName: slot.comp.name || artOf(slot.comp), wrapLen: len, side, ord, branch: name,
          label: `Надеть ${sleeveWord_(slot.kind, "on", [artOf(slot.comp)])} ${name} — ${sleeveArt_(slot.kind, artOf(slot.comp))}, ${mm(len)}` });
      });
      if (braidEp_(ep)) shrinkLayers.filter((layer) => !layer.trunk).forEach((layer, i) => {
        const len = braidLenOf_(ep, layer.len), n = i ? String(i + 1) : "";
        out.push(...shrinkLayerOps_(layer.comp, len, `${side}${ord}${n}`, `на ветвь ${name}`, `на ветви ${name}`, name));
      });
      const tube = shrink ? { art: artOf(shrink.comp), name: shrink.comp.name || artOf(shrink.comp), kind: tubeKind_(shrink.comp) } : null;
      if (tube) {
        out.push({ type: "insTut", opKey: `onTubes${side}${ord}`, tmplHint: "INS_TUT", cat: "Монтаж", harness: true, side, ord, tutCount: 1,
          tutArt: tube.art, tutName: tube.name, branch: name, label: `Надеть ${tube.kind} ${name} — ${short(tube.art)}` });
      }
      if (marks.length) {
        out.push({ type: "insTut", opKey: `onMark${side}${ord}`, tmplHint: "INS_TUT", cat: "Монтаж", markTube: true, side, ord, tutCount: markCount,
          shrinkMaterials: tubeMaterials_(marks), marks: marks.map((t) => t.spec),
          branch: name, label: `Надеть метки ${name} — ${marked}` });
      }
      if (tube) {
        out.push({ type: "heatTut", opKey: `heatShr${side}${ord}`, side, ord, harness: true, cat: "Усадка", tutCount: 1, tutArt: tube.art, tutName: tube.name,
          tmplHint: isGlueSleeve_(shrink!.comp) ? "HEAT_TTK_short" : "HEAT_TYT_short", label: `Усадка ${tube.kind} на разъёме ${name} — ${short(tube.art)}` });
      }
      const shrunk = marks.filter((t) => t.shrink);
      if (shrunk.length) {
        out.push({ type: "heatTut", opKey: `heatMark${side}${ord}`, tmplHint: "HEAT_TYT_short", cat: "Усадка", markTube: true, side, ord,
          shrinkMaterials: tubeMaterials_(shrunk),
          tutCount: shrunk.reduce((n, t) => n + t.spec.qty, 0), branch: name, label: `Усадка маркировки ${name} — ${shrunk.map(markTitle).join(", ")}` });
      }
      out.push(...markInstalls(key, name));
      return out.map((o) => ({ ...o, pf: key }));
    });

    // ── 3. Группы сростков ──
    const groupOps: OpSpec[] = groups.flatMap((g, i) => {
      const out: OpSpec[] = [];
      const pairs = twistAt.get(g.key) || 0;
      if (pairs) out.push({ type: "twist", opKey: `twistS${i + 1}`, cat: "Свивка", units: pairs, twistPairs: twistPairsAt.get(g.key) || [],
        label: `Свивка перед сростками${g.names ? ` ${g.names}` : ""} — ${pairs} ${pluralRu(pairs, "пара", "пары", "пар")}` });
      const groupSizes = g.splices.length ? g.splices.map((s) => Math.max(2, s.ends.length)) : sizes.slice(drawn.length);
      out.push(...spliceGroupOps_(groupSizes, g.names, groups.length > 1 ? i + 1 : 0, groupSleeves_(g.splices.map((s) => s.id), g.rest), g.splices.map((s) => s.id)));
      if (groups.length > 1) out.forEach((o) => { o.branch = g.names || "остальные"; });
      link(g.key, FINAL, g.name);
      // Сростки без точки на схеме: их провода — из всех партий резки.
      if (g.rest) cutOps.forEach((o) => link(`pf-${o.opKey}`, g.key));
      return out.map((o) => ({ ...o, pf: g.key }));
    });

    // ── 4. ТУТ на месте Б (владелец 17.10): сростки, ветви прямо на сторону В и трубки на жгут → надеть по КД → усадка ──
    const heatHs = kept.find((o) => o.opKey === "heatHs");
    const hsOps: OpSpec[] = [];
    if (hsPf) {
      const pieces = sleeves.harness.reduce((n, s) => n + s.cnt, 0);
      hsOps.push({ type: "insTut", opKey: "insSleeves", tmplHint: "INS_TUT", cat: "Монтаж", harness: true, tutCount: pieces,
        shrinkMaterials: tubeMaterials_(sleeves.harness.map((item) => item.comp)),
        label: `Надеть трубки: ${sleeves.harness.map((s) => `${artOf(s.comp)} на жгут — ${s.cnt} шт`).join("; ")}` });
      if (heatHs) hsOps.push(heatHs);
    }

    // ── 5. Изделие: трубки на ствол (без ПФ «ТУТ на месте Б») → усадка → разъёмы В и разъёмы А без ветви → остальное ──
    const finalOn: string[] = [];
    let finalPieces = 0;
    const tube = (c: Comp) => { const name = artOf(c); return /^\s*(?:тут|ттк)/i.test(name) ? name : `${tubeKind_(c)} ${name}`; };
    sleeves.jacket.forEach((x) => { finalOn.push(`${tube(x.comp)} на место разделки ${endRu_(x.side)} — ${x.count} шт`); finalPieces += x.count; });
    sleeves.conn.filter((x) => !branchOf(x.ep)).forEach((x) => { finalOn.push(`${tube(x.comp)} поверх разъёма ${x.tag}`); finalPieces += 1; });
    // Метки изделия (G09, 10.12) — своей операцией «Надеть метки» с таблицей «метка → куда» сразу после трубок, до монтажа разъёмов.
    const finalMarks = markTubes.filter((t) => markBlock(t) === FINAL);
    // Простая сборка: трубки на жгут надеваются здесь же, до пайки концов (усадка — после, ниже).
    if (hsOn && !hsPf) sleeves.harness.filter((s) => s.cnt > 0).forEach((s) => { finalOn.push(`${artOf(s.comp)} на жгут — ${s.cnt} шт`); finalPieces += s.cnt; });
    const tubesOn = finalOn.length;
    sleeves.housings.filter((ep) => !branchOf(ep)).forEach((ep) => { const c = getCompById(ep.connId); finalOn.push(`детали корпуса ${epName_(ep)}${c ? ` (${artOf(c)})` : ""}`); });
    const finalOps: OpSpec[] = [...kept.filter((o) => blockOf(o) === FINAL && prepKeys(o))];
    // При ПФ «ТУТ на месте Б» трубки изделия — своим ключом и подписью «перед разъёмами»: ключ ЭТК «на жгут» уже занят.
    if (finalOn.length) finalOps.push({ type: "insTut", opKey: hsPf ? "insSleevesB" : "insSleeves", tmplHint: "INS_TUT", cat: "Монтаж", harness: true,
      shrinkMaterials: tubeMaterials_([...sleeves.jacket.map((item) => item.comp),
        ...sleeves.conn.filter((item) => !branchOf(item.ep)).map((item) => item.comp),
        ...(!hsPf ? sleeves.harness.map((item) => item.comp) : [])]),
      tutCount: finalPieces || 1, ...(hsPf ? { branch: "перед разъёмами" } : {}),
      label: `${tubesOn ? "Надеть трубки" : "Надеть детали корпуса"}: ${finalOn.join("; ")}` });
    if (finalMarks.length) finalOps.push({ type: "insTut", opKey: "onMark", tmplHint: "INS_TUT", cat: "Монтаж", markTube: true,
      tutCount: finalMarks.reduce((n, t) => n + t.spec.qty, 0), shrinkMaterials: tubeMaterials_(finalMarks), marks: finalMarks.map((t) => t.spec),
      label: `Надеть метки — ${finalMarks.map(markTitle).join(", ")}` });
    // Ствол (G1): рукав на ствол, нитяной бандаж и усадка ТУТ поверх него — после трубок изделия (ветви с их трубками уже
    // собраны), до монтажа разъёмов стороны В: трубку на ствол и ТУТ бандажа надевают со свободного конца.
    // Свободный конец у трубки на ствол есть всегда: ветви — на одной стороне, разъёмы другой монтируются в изделии после
    // неё, а ПФ «Разъём X собран» рукав на ствол отменяет (connBlocks).
    const sideList_ = (side: Side) => rangeText_([...new Set(endpointsOnSide_(side).filter((e) => !!e.connId).map(epBare_))]);
    finalOps.push(...trunkOps_(trunks, lace_(), comps(), sleeveWords_, laceCoverUsedMm_, sheetRules_() ? { sides: { A: sideList_("A"), B: sideList_("B") } } : null, endRu_("B")));
    shrinkLayers.filter((layer) => layer.trunk).forEach((layer, i) => finalOps.push(...shrinkLayerOps_(layer.comp, layer.len, `Trunk${i ? i + 1 : ""}`, "на ствол", "на стволе", "ствол")));
    finalOps.push(...kept.filter((o) => blockOf(o) === FINAL && !prepKeys(o) && o !== heatHs));
    // Усадка термоусадки на жгуте — после пайки и обжима концов (раньше шла сразу за надеванием).
    if (heatHs && !hsPf) finalOps.push(heatHs);
    finalOps.push(...markInstalls(FINAL, ""));
    const markHeat = finalMarks.filter((t) => t.shrink).reduce((n, t) => n + t.spec.qty, 0);
    if (markHeat) finalOps.push({ type: "heatTut", opKey: "heatMark", tmplHint: "HEAT_TYT_short", cat: "Усадка", markTube: true, tutCount: markHeat,
      shrinkMaterials: tubeMaterials_(finalMarks.filter((tube) => tube.shrink)),
      label: `Усадка маркировки — ${markHeat} шт` });

    // Ветвь, которая никуда не ведёт, и любой ПФ без выхода — в изделие.
    const ordered0 = [...sources, ...wmOps.map((o) => ({ ...o, pf: WM })), ...branchOps, ...groupOps, ...hsOps.map((o) => ({ ...o, pf: HS })), ...finalOps.map((o) => ({ ...o, pf: FINAL }))];
    // Правила G3: одинаковые концы ПФ — «× N», заливка компаундом — после пайки залитых концов.
    const ordered = groupRules_() ? withPot_(groupEnds_(ordered0), FINAL) : ordered0;
    const used = new Set(ordered.map((o) => o.pf!));
    if (used.has(HS)) names.set(HS, "ТУТ на месте Б");
    used.forEach((key) => { if (key !== FINAL && ![...edgeItems.keys()].some((id) => id.startsWith(`${key}>`))) link(key, FINAL, names.get(key) || ""); });
    // Ветви и группы сростков идут в изделие через ПФ «ТУТ на месте Б»: трубка на жгут надевается на собранный ствол.
    if (used.has(HS)) {
      const kits = new Set([TUBES, BRAID, MARK, WMP, ...cutOps.map((o) => `pf-${o.opKey}`)]);
      [...edgeItems.entries()].forEach(([id, items]) => {
        const [from, to] = id.split(">");
        if (to !== FINAL || from === HS || kits.has(from)) return;
        edgeItems.delete(id);
        items.forEach((count, item) => link(from, HS, item, count));
        if (!items.size) link(from, HS);
      });
    }
    // Короткие разные имена ПФ (владелец 16.10): «Резка + обжим SYM, зачистка — X1, X2», «Резка хвостов + лужение»,
    // «Резка трубок», «Резка оплётки», «Маркировка», ветви, группы сростков; изделие — наименование сборки.
    names.set(TUBES, "Резка трубок"); names.set(BRAID, `Резка ${(sleeveKinds.length ? sleeveKinds : ["braid" as const]).map((k) => SLEEVE_KINDS_[k].gen).join(" и ")}`); names.set(MARK, "Маркировка");
    names.set(WMP, kdPrint ? "Напечатанная маркировка" : "Маркировка проводов"); names.set(WM, "Провода с маркировкой");
    names.set(FINAL, findKey(/наименование/i).trim() || "Изделие");
    const taken = new Map<string, number>();
    cutOps.forEach((o) => {
      const name = cutName(o);
      const n = (taken.get(name) || 0) + 1;
      taken.set(name, n);
      names.set(`pf-${o.opKey}`, n > 1 ? `${name} (${n})` : name);
    });
    const blocks: PfBlock[] = [...used].map((key) => ({
      key, name: names.get(key) || "",
      ...(key === TUBES || key === BRAID || key === MARK || key === WMP || cutOps.some((o) => `pf-${o.opKey}` === key) ? { kit: true } : {}),
      ...(key === FINAL ? { final: true } : {}),
    }));
    if (!used.has(FINAL)) blocks.push({ key: FINAL, name: names.get(FINAL) || "", final: true });
    // Что идёт по стрелке — строкой «Вход» ЭТК на ПФ (владелец 16.10): провода партии одной строкой «НВ4 0,12 белый, синий —
    // 2 шт», трубки, отрезки оплётки и маркировки — каждая своей «ТТК 8/2 — 1 шт»; из ветви и группы — их имя.
    const cutKeys = new Set(cutOps.map((o) => `pf-${o.opKey}`));
    const edges: PfEdge[] = [...edgeItems.entries()].map(([id, items]) => {
      const [from, to] = id.split(">");
      const list = [...items.entries()];
      return { from, to, items: cutKeys.has(from) && list.some(([, count]) => count) ? [wiresItem_(list)]
        : list.map(([item, count]) => (count ? `${item} — ${count} шт` : item)) };
    }).filter((e) => blocks.some((b) => b.key === e.from) && blocks.some((b) => b.key === e.to));
    graph_ = { blocks, edges };
    return ordered;
  }

  // ── Шаблоны и времена ──
  // Один шаблон на код операции (миграция 0192): сторона — у операции, не у шаблона.
  function pickCoaxTemplate_(hint: string) {
    const norm = (s: string) => String(s || "").toLowerCase().replace(/\s+/g, "");
    const target = norm(hint);
    const hit = (D.templates || []).find((t) => norm(String(t.title || "").split("|")[0]) === target);
    return hit ? hit.id : "";
  }
  /** Шаблон с таким id есть в библиотеке (пустая библиотека — не проверяем: справочник ещё не загружен). */
  const inLibrary_ = (id: string) => !(D.templates || []).length || (D.templates || []).some((t) => t.id === id);
  function autoPickTemplate(spec: OpSpec) {
    const opKey = spec.opKey;
    if (S.selectedTemplates[opKey] && inLibrary_(S.selectedTemplates[opKey])) return S.selectedTemplates[opKey];
    const cat = spec.cat || OP_CATEGORY_MAP[opKey];
    if (!cat) return "";
    const n = (s: string) => (s || "").replace(/\(A\)/g, "(А)").replace(/\(B\)/g, "(В)").toLowerCase().replace(/[_\-|.+()\s]+/g, " ").trim();
    // Буква стороны в конце категории: «(А)», «(В)»; по правилам 7 карта пишет «(Б)».
    const stripSide = (s: string) => s.replace(lettersAB_() ? / [авб]$/ : / [ав]$/, "");
    const targetBase = stripSide(n(cat));
    if (!targetBase) return "";
    const ec = (t: Tmpl) => {
      const stored = (t.category || "").trim();
      const raw = stored ? n(stored) : (() => { const p = (t.title || "").split("|"); return p.length > 1 ? n(p[p.length - 1]) : ""; })();
      return stripSide(raw);
    };
    const cands = (D.templates || []).filter((t) => ec(t) === targetBase);
    if (!cands.length) return "";
    if (cands.length === 1) return cands[0].id;
    // Правила 6: шаг числом (terminalCard_); прежние — кусок текста шага в названии карты («2» находит «1.25»).
    if (spec.termArt && opsRules_()) {
      const code = terminalCard_(spec.termArt).toLowerCase();
      const hit = code ? cands.find((t) => String(t.title || "").split("|")[0].trim().toLowerCase() === code) : undefined;
      if (hit) return hit.id;
    } else if (spec.termArt) {
      const terRec = findTerRecord_(spec.termArt);
      const step = terRec ? (terRec.step || "") : "";
      if (step) {
        const sd = step.replace(",", "."), sc = step.replace(".", ",");
        const stepHit = cands.find((t) => t.title.includes(sd) || t.title.includes(sc));
        if (stepHit) return stepHit.id;
      }
    }
    return cands[0].id;
  }
  function pickTemplateForOp_(spec: OpSpec) {
    if (spec.tmplHint) return pickCoaxTemplate_(survivor_(spec.tmplHint));
    if (spec.opKey === "cutWire" && (spec.stripCount || 0) > 0) {
      const re = new RegExp("cut_wire\\+" + spec.stripCount + "strip", "i");
      const hit = (D.templates || []).find((t) => re.test(String(t.title || "").split("|")[0]));
      if (hit) return hit.id;
    }
    return autoPickTemplate(spec);
  }
  /** renderOpsCard: сохранённый шаблон операции (ручной или автоподобранный при первом показе — он «залипает»),
   *  иначе автоподбор. Резка, лента/оплётка и коакс без ручного выбора пересчитываются всегда: ключи резки
   *  cutWire1…N идут по порядку партий, и при перегруппировке тот же ключ достаётся резке другого вида. */
  function templateIdFor(spec: OpSpec) {
    // Dedicated assembly stages cannot inherit a generic coax card, including an old manual selection.
    // A crimped centre contact never keeps the shield-crimp card (PRS_SLEEVE_coax), even as an old manual choice.
    if (S.tab === "coax" && ((isFakra_() && (spec.side || S.coax.fakraCutStrip)) || spec.connColor || spec.markMaterial === "tape" || spec.protective
      || spec.type === "coaxPinCrimp")) return pickTemplateForOp_(spec);
    // Залипший (не ручной) шаблон с другим кодом, чем просит правило генератора, тоже пересчитывается, если карта с
    // нужным кодом есть: 713К.4 КБ1 (17.10) — резка маркировки ушла на PRINT_MARK_TUBE, а у ключа cutMark остался
    // CUT_TUT_short (резка трубок: не тот станок, не те дефекты).
    // Операция «× N» (G3): карта и время первого конца группы, пока у самой группы своих нет.
    const key = !S.selectedTemplates[spec.opKey] && spec.tmplFrom && S.selectedTemplates[spec.tmplFrom] ? spec.tmplFrom : spec.opKey;
    const stuck = S.selectedTemplates[key];
    // Залипшего id нет в библиотеке (шаблон стороны (A)/(B) слит в один, 0192) — подбор заново.
    if (stuck && !inLibrary_(stuck)) return pickTemplateForOp_(spec);
    const want = survivor_((spec.tmplWant || spec.tmplHint || "").trim());
    const stuckCode = stuck ? String((D.templates || []).find((t) => t.id === stuck)?.title || "").split("|")[0].trim() : "";
    const outdated = !!stuck && !!want && !!stuckCode && stuckCode.toLowerCase() !== want.toLowerCase() && hasTemplateCode_(want);
    const autoRepick = (/^cutWire\d*$/.test(spec.opKey) || spec.type === "insWrap" || S.tab === "coax" || outdated)
      && !S.manualTemplates.includes(key);
    return (autoRepick ? pickTemplateForOp_(spec) : (S.selectedTemplates[key] || pickTemplateForOp_(spec))) || "";
  }
  /** Операции монтажа меток, у которых выбрана карта печати (аудит 23.11, A4: Orange Pi оп. 22 — PRINT_MARK_TUBE на
   *  установке хлястика): предупреждение на каждую. Ручной выбор не переписывается молча; залипший заменяет правило
   *  `outdated`, когда в библиотеке есть карта монтажа. */
  /** «В архив» (#1501): операция черновика формы, чья карта ушла в архив (её нет в этой ЭТК, генератору она скрыта), не
   *  пропадает молча: предупреждение с картой, которую подбор поставил вместо неё, или «замены нет» (тогда операции без
   *  карты в сборке не будет). Слитая строка (MERGED_OPS_) называет оставшуюся. */
  function archivedDraftWarnings_(): string[] {
    const archived = D.archived;
    if (!archived || (!archived.templateIds.length && !archived.codes.length)) return [];
    const ids = new Set(archived.templateIds);
    const seen = new Set<string>();
    return getActiveOps().flatMap((spec) => {
      const key = !S.selectedTemplates[spec.opKey] && spec.tmplFrom && S.selectedTemplates[spec.tmplFrom] ? spec.tmplFrom : spec.opKey;
      const was = S.selectedTemplates[key];
      if (!was || inLibrary_(was) || !ids.has(was) || seen.has(spec.opKey)) return [];
      seen.add(spec.opKey);
      const old = (archived.names?.[was] || was).trim();
      const now = templateCode_(templateIdFor(spec));
      const merged = MERGED_OPS_[old];
      const name = spec.label || spec.opKey;
      return [now
        ? `«${name}»: карта ${old} в архиве — в форме вместо неё ${now}. Проверьте операцию: при сохранении ЭТК встанет ${now}.`
        : `«${name}»: карта ${old} в архиве, замены в библиотеке нет${merged ? ` (строка слита в ${merged})` : ""} — выберите карту, иначе операции не будет в ЭТК.`];
    });
  }
  /** Выбранные правила недоступны (нет INS_TUT_long): сборка — по правилам 3, строка «Проверки» говорит об этом. Предупреждение,
   *  а не стоп: операции и метка версии сходятся; выпуск — с причиной, как у любого предупреждения. */
  function rulesUnavailableWarnings_(): string[] {
    const chosen = S.genRules || 0;
    return chosen > rules_()
      ? [`В справочнике нет операции ${TUT_LONG_CODE_} (карта и строка БД.ОП) — правила ${chosen} недоступны: карта собрана по правилам ${rules_()}`] : [];
  }
  /** Правила 6: INS_tape выбрана для ленты, которую мотают вручную, а в строке БД.ОП стоит станок (ревизия 17.12, § 4: строка —
   *  «Машина бандажная», карта — ручная обмотка). Выбор не меняется — технологу проверить станок и время. */
  function tapeMachineWarnings_(): string[] {
    if (!opsRules_()) return [];
    const row = (D.ops || []).find((op) => (op.opNumber || "").trim().toLowerCase() === TAPE_HAND_CODE_.toLowerCase());
    const machine = (row?.machine || "").trim();
    if (!machine || !/[^\s/]/.test(machine.replace(/^\//, ""))) return [];
    const used = getActiveOps().some((spec) => spec.type === "insWrap" && templateCode_(templateIdFor(spec)).toLowerCase() === TAPE_HAND_CODE_.toLowerCase());
    return used ? [`Лента вручную — ${TAPE_HAND_CODE_}, а в строке БД.ОП станок «${machine.replace(/^\//, "")}»: проверьте станок и время ${TAPE_HAND_CODE_}`] : [];
  }
  function markPhaseConflicts_(): string[] {
    return getActiveOps().flatMap((spec) => {
      const code = templateCode_(templateIdFor(spec));
      return markPhaseConflict(spec.markPhase, code)
        ? [`«${spec.label || spec.opKey}»: для монтажа меток выбрана карта печати ${code} — выберите карту монтажа.`] : [];
    });
  }
  function templateCode_(id: string) {
    return String((D.templates || []).find((t) => t.id === id)?.title || "").split("|")[0].trim();
  }
  /** renderOpsCard: `selectedTemplates[opKey] = sel.value` для каждой показанной операции. null — запоминать нечего. */
  function stickTemplates() {
    let next: Record<string, string> | null = null;
    for (const spec of getActiveOps()) {
      const id = templateIdFor(spec);
      if (id && S.selectedTemplates[spec.opKey] !== id) next = { ...(next || S.selectedTemplates), [spec.opKey]: id };
    }
    return next;
  }
  function matchOpByTitle(title: string) {
    const ops = D.ops || [];
    if (!title || !ops.length) return null;
    const pipeSep = title.indexOf(" | ");
    if (pipeSep <= 0) return null;
    const code = title.substring(0, pipeSep).trim().toLowerCase();
    return ops.find((op) => (op.opNumber || "").trim().toLowerCase() === code) || null;
  }
  /** onTemplateSelect: запись БД.ОП по коду шаблона + времена из неё. Ручная правка времён живёт до следующей
   *  перерисовки карточки операций (любой другой правки формы) — тогда времена снова из БД.ОП, как в SUPPLYMAP. */
  function opRow(spec: OpSpec) {
    const templateId = templateIdFor(spec);
    const tmpl = (D.templates || []).find((t) => t.id === templateId);
    const title = tmpl ? tmpl.title + " " + (tmpl.category || "") : "";
    const matched = matchOpByTitle(title);
    const nt = (v: string) => (v ? String(v).replace(",", ".") : "");
    const own = S.times[spec.opKey] || (spec.tmplFrom ? S.times[spec.tmplFrom] : undefined);
    const times = own && own.tmpl === templateId ? own
      : { tmpl: templateId, tPrep: matched ? nt(matched.tPrep) : "", tOp: matched && !spec.noNorm ? nt(matched.tOp) : "", tMachine: matched ? nt(matched.tMachine) : "" };
    const info = matched ? `✓ БД.ОП: ${matched.opName}${matched.opNumber ? " | " + matched.opNumber : ""}`
      : title.trim() ? "— операция в БД.ОП не найдена, введите времена вручную" : "— выберите шаблон —";
    /** Норма не задана (G1): у операции своя норма, а время на штуку не поставлено. */
    const noNorm = !!spec.noNorm && !String(times.tOp ?? "").trim();
    return { templateId, matched, times, info, noNorm };
  }

  // ── Config ──
  function findKey(pattern: RegExp) {
    const e = Object.entries(D.assemblyInfo || {}).find(([k]) => pattern.test(k));
    return e ? String(e[1] ?? "") : "";
  }
  function buildConfigCoax_() {
    const sideB = !!S.coax.sideB;
    const recA = coaxRecForSide_("A");
    const recB = sideB ? coaxRecForSide_("B") : null;
    const fakra = (side: CoaxSide) => (side?.kind ? { kind: side.kind, parts: side.parts || [] } : {});
    const mkSide = (rec: CoaxRec | null, art: string, pinType: string, connName: string, shield: string, ext: object = {}) => (art ? {
      article: art, connName: connName || "", ...ext,
      ...(rec?.channels ? { channels: rec.channels } : {}),
      type: rec ? rec.type : "", wire: rec ? rec.wire : "", mfr: rec ? rec.mfr : "", program: rec ? rec.program : "",
      ...coaxDia_(), l1: rec ? rec.l1 : "", l2: rec ? rec.l2 : "", l3: rec ? rec.l3 : "",
      lPlus: rec ? rec.lPlus : "", lMinus: rec ? rec.lMinus : "", pinType, shield,
    } : null);
    const ops = getActiveOps().map((spec) => {
      const row = opRow(spec);
      const machine = spec.machine ? Object.values(COAX_MACHINES).find((m) => m.model === spec.machine) : null;
      return { type: spec.type, opKey: spec.opKey, side: spec.side || "", units: spec.units || 1, templateId: row.templateId,
        ...(spec.shrinkMaterials ? { shrinkMaterials: spec.shrinkMaterials } : {}),
        opNum: row.matched ? (row.matched.opNumber || "") : "", tPrep: canonNumber_(row.times.tPrep), tOp: canonNumber_(row.times.tOp), tMachine: canonNumber_(row.times.tMachine),
        ...(machine ? { machine: { model: machine.model, inventory: machine.inventory, name: machine.name } } : {}),
        ...(spec.coaxMarks ? { marks: spec.coaxMarks } : spec.marks ? { marks: spec.marks } : {}),
        ...(spec.markMaterial ? { markMaterial: spec.markMaterial } : {}),
        ...(spec.markPhase ? { markPhase: spec.markPhase } : {}),
        ...(spec.protective ? { protective: true } : {}),
        ...(spec.printedTube ? { printedTube: true } : {}),
        ...(spec.endTut ? { endTut: true, tutArt: coaxEndTutComp_()?.art || "", tutName: coaxEndTutComp_()?.name || "" } : {}),
        ...(spec.connColor ? { connColor: spec.connColor, label: spec.label } : {}),
        ...(spec.stripSides ? { stripSides: spec.stripSides } : {}),
        ...(spec.clampSides ? { clampSides: spec.clampSides } : {}),
        ...(spec.parts?.length ? { parts: spec.parts } : {}),
        ...(spec.noTooling ? { noTooling: true } : {}),
        // FAKRA/HFM: у каждой операции своё русское название в ЭТК (сервер ставит его вместо общего имени карты).
        // С заводским номером своё название — только у добавленных им операций; прежние сохраняют имя карты.
        ...((isFakra_() || (S.coax.serialMark && SERIAL_OP_KEYS_.has(spec.opKey))) && spec.label ? { label: spec.label } : {}),
        ...(spec.vswrControl ? { vswrControl: spec.vswrControl } : {}) };
    });
    const serialTube = !isFakra_() && !!S.coax.serialMark && S.coax.markMaterial !== "tape";
    const covered = (S.coax.markMaterial === "tape" || serialTube) && !!S.coax.markProtect;
    const tut = S.coax.markMaterial === "tape" || covered ? coaxMarkDefaults(comps()).protect : coaxBomTut_();
    // Длина напечатанного: этикетка — по профилю ОБ.102, трубка — заданная; от неё прозрачная ТУТ (+10 мм).
    const printedMm = serialTube ? parseDecimal_(S.coax.markTubeLen) || COAX_SERIAL_TUBE_MM : S.coax.labelProfile?.lengthMm || 0;
    const endTut = getActiveOps().some((op) => op.endTut);
    const serial = S.coax.serialMark && !isFakra_() ? S.coax.marks?.find((mark) => mark.serial) : undefined;
    const cable = coaxBomCableComp_(), sleeve = coaxBomSleeve_();
    const cableCard = coaxCardChoice(D.coaxCards || [], S.coax.cableCard, cable);
    const vswrControl = coaxVswrControl_(S.coax);
    // Норма заказчика — только у сборки с разъёмом на стороне В и проверкой КСВН.
    const vswrCustomer = sideB && vswrControl?.mode !== "none" ? coaxVswrCustomer_(S.coax.vswrCust) : null;
    return {
      mode: "coax", tab: "coax",
      assemblyIndex: findKey(/индекс/i),
      assemblyName: findKey(/наименование/i),
      partQty: partQtyFromInfo_(),
      coax: {
        cableLength: coaxCutLength(S.coax) || "",
        ...(S.coax.lengthBasis ? { lengthBasis: S.coax.lengthBasis, finishedLength: custNumber(S.coax.finishedLength),
          lPlusA: custNumber(S.coax.lPlusA), lPlusB: custNumber(S.coax.lPlusB) } : {}),
        ...(S.coax.fakraCutStrip ? { fakraCutStrip: true } : {}),
        // Свод инструкций 708К. (17.11): the finished-length recipe gets the short common cards (etk_builder.coax_short_steps).
        ...(S.coax.lengthBasis === "finished" ? { shortCards: true } : {}),
        ...(S.coax.finishedLengthFrom ? { finishedLengthFrom: S.coax.finishedLengthFrom } : {}),
        ...(S.coax.markMaterial ? { markMaterial: S.coax.markMaterial, markProtect: !!S.coax.markProtect } : {}),
        ...(S.coax.marks ? { marks: S.coax.marks } : {}),
        ...(S.coax.connColor ? { connColor: S.coax.connColor } : {}),
        ...(covered
          ? { tutLengths: coaxCoverLengths(printedMm), ...(printedMm > 0 ? { coverPrintedMm: printedMm } : {}),
              ...(endTut ? { tutLength: parseDecimal_(S.coax.tutLen) || 20 } : {}) }
          : { tutLength: parseDecimal_(S.coax.tutLen) || 20 }),
        ...(S.coax.labelProfile && S.coax.markMaterial === "tape" ? { labelProfile: { ...S.coax.labelProfile } } : {}),
        ...(serial ? { serial: { template: coaxSerialText(D.projectNo || "", serialItem_(D), S.coax.serialProduct),
          designation: coaxSerialProduct(D.projectNo || "", serialItem_(D), S.coax.serialProduct),
          productKind: S.coax.serialProduct?.trim() ? "custom" : "kb", carrier: serialTube ? "tube" : "tape", qr: !!serial.qr,
          ...(serialTube ? { tubeLengthMm: printedMm } : S.coax.labelProfile ? { profile: { ...S.coax.labelProfile } } : {}) } } : {}),
        tutArt: tut?.art || "", tutName: tut?.name || "",
        cableArt: cable?.art || "", cableName: cable?.name || "",
        ...(cableCard ? { cableCard } : {}),
        sleeveArt: sleeve?.art || "", sleeveName: sleeve?.name || "",
        shieldType: coaxShieldOf_("A"),
        sideA: mkSide(recA, S.coax.sideA ? S.coax.sideA.art : "", S.coax.pinA, S.coax.sideA ? S.coax.sideA.name : "", coaxShieldOf_("A"), fakra(S.coax.sideA)),
        sideB: mkSide(recB, S.coax.sideB ? S.coax.sideB.art : "", sideB ? S.coax.pinB : "", S.coax.sideB ? S.coax.sideB.name : "", coaxShieldOf_("B"), fakra(S.coax.sideB)),
        ...(coaxCables_() > 1 ? { cables: coaxCables_() } : {}),
        ...(vswrControl ? { vswrControl } : {}),
        ...(vswrCustomer ? { vswrCustomer } : {}),
      },
      ops, ...(S.opOrder?.length ? { opOrder: S.opOrder } : {}),
    };
  }
  function applyTwistAllowance_(wires: Array<{ art: string; name: string; length: number }>, tw: { enabled: boolean; pitch: string; wireDia: string; mode: string; pairs: number[][]; wireIndices: number[] }) {
    if (!tw || !tw.enabled) return;
    const p = parseDecimal_(tw.pitch) || 0;
    if (p <= 0) return;
    const manualD = parseDecimal_(tw.wireDia) || 0;
    const idx = new Set<number>();
    if (tw.mode === "pairs") (tw.pairs || []).forEach((group) => group.forEach((i) => idx.add(i)));
    else (tw.wireIndices || []).forEach((i) => idx.add(i));
    wires.forEach((w, i) => {
      if (!idx.has(i) || !(w.length > 0)) return;
      const d = S.twist.diaManual && manualD > 0 ? manualD : (lookupWireDia_(w.art) || lookupWireDia_(w.name) || manualD);
      if (d > 0) w.length = Math.round(w.length * twistTakeupFactor_(d, p));
    });
  }
  /** `build_config.route` «Сложной сборки» («source»: «generated» — ручная правка «Править ПФ» его перекрывает): блоки
   *  схемы ПФ генератора с номерами операций в сборке (`list` — операции с шаблоном, в своём порядке). ПФ без операций
   *  (у всех нет шаблона) выпадает — его входы идут прямо к его выходам; изделие без операций — схемы нет (сервер режет
   *  ЭТК на ПФ своим правилом). */
  function complexRoute_(list: OpSpec[]): Record<string, unknown> | null {
    const graph = graph_;
    if (!graph || !list.length || list.some((spec) => !spec.pf)) return null;
    const positions = new Map<string, number[]>();
    list.forEach((spec, index) => positions.set(spec.pf!, [...(positions.get(spec.pf!) || []), index + 1]));
    let edges = graph.edges.map((edge) => ({ ...edge, items: [...edge.items] }));
    const join = (from: string, to: string, items: string[]) => {
      if (from === to) return;
      const same = edges.find((edge) => edge.from === from && edge.to === to);
      if (same) same.items = [...new Set([...same.items, ...items])];
      else edges.push({ from, to, items: [...items] });
    };
    graph.blocks.filter((block) => !block.final && !positions.has(block.key)).forEach((block) => {
      const ins = edges.filter((edge) => edge.to === block.key), outs = edges.filter((edge) => edge.from === block.key);
      edges = edges.filter((edge) => edge.to !== block.key && edge.from !== block.key);
      ins.forEach((input) => outs.forEach((output) => join(input.from, output.to, input.items)));
    });
    const final = graph.blocks.find((block) => block.final);
    if (!final || !positions.has(final.key)) return null;
    const blocks = graph.blocks.filter((block) => positions.has(block.key));
    return {
      source: "generated",
      blocks: blocks.map((block) => ({
        key: block.key, ...(block.name ? { name: block.name } : {}), ops: positions.get(block.key)!, final: !!block.final,
        ...(block.kit ? { kit: true } : {}),
      })),
      edges: edges.map((edge) => ({ from: edge.from, to: edge.to, per_unit: 1, ...(edge.items.length ? { item: edge.items.join("; ") } : {}) })),
    };
  }
  /** Конфиг режима + «Контроль ОТК» КБ (общий для всех режимов генератора). */
  function buildConfig(): Record<string, unknown> {
    const cfg0 = buildConfigMode_();
    // Версия правил генератора — в самой сборке (1462), рядом с остальными полями: и у карты без снимка формы (пакетная
    // сборка). Нет поля — правила до 17.12; у выданных карт его нет, и пересборка без перевода его не добавляет.
    // Правила 4 в сборке пишутся, только если карта INS_TUT_long была в библиотеке: иначе сборка шла по правилам 3, и позже
    // (когда карту добавят) окно «Перевести» должно её предложить, а не считать карту уже новой.
    // Правила 6 без INS_TUT_long: метка 3, и операции по правилам 3 (rules_). Правила 4–5 — прежняя метка 3 (как до правил 6).
    const stamped = S.genRules && S.genRules >= GEN_RULES_TUT_LONG_ && !hasOperation_(TUT_LONG_CODE_) ? GEN_RULES_GROUPS_ : S.genRules;
    const cfg1 = stamped ? { ...cfg0, genRules: stamped } : cfg0;
    // Правила 7: буквы концов «А/Б» — своим полем, по выбранным правилам (S.genRules): метка правил может быть опущена до 3
    // (нет INS_TUT_long), а подписи всё равно с «Б» — лист ЭТК и сервер читают буквы отсюда, не из метки. Карты 6 и ниже — без поля.
    const cfg = lettersAB_() ? { ...cfg1, endLetters: END_LETTERS_AB_ } : cfg1;
    const otk = otkControl_(S);
    return otk ? { ...cfg, otkControl: otk } : cfg;
  }
  function buildConfigMode_(): Record<string, unknown> {
    if (S.topology) {
      const problems = topologyProblems_();
      if (problems.length) throw new Error(problems.join("\n"));
    }
    if (S.tab === "rework") return reworkConfig_();
    if (S.tab === "coax") return buildConfigCoax_();
    const sideB = endpointsOnSide_("B").length > 0;
    const epA = firstCrimpEndpoint_("A"), epB = sideB ? firstCrimpEndpoint_("B") : null;
    const termA = getCompById(epA?.termId);
    const termB = sideB ? getCompById(epB?.termId) : null;
    const activeWires = activeWires_();
    const shared = sharedLength();
    const wires = activeWires.map((w) => {
      const comp = getCompById(w.compId);
      const own = S.advancedLength ? (w.length || 0) : topologyOn_() ? S.drawingLength : 0;
      const len = own > 0 ? Math.round((own + getLengthAdjustment_(w.idx).total) * 100) / 100 : shared;
      return {
        name: comp ? comp.name : "", art: comp ? comp.art : "", qty: w.qty || 1, length: len,
        ...(topologyOn_() ? { idx: w.idx } : {}),
        ...(wireCores_(w) > 1 && !allRjEndpoints_() ? { cores: wireCores_(w) } : {}),
        ...(coreColors_(w).some(Boolean) ? { coreColors: coreColors_(w) } : {}),
      };
    });
    const epOrder: Record<string, number> = {};
    let oi = 0;
    (["A", "B"] as Side[]).forEach((side) => endpointsOnSide_(side).forEach((e) => { epOrder[e.id] = oi++; }));
    const sourceBranch_ = (ep: Endpoint, wIdx: number) => {
      for (const o of S.endpoints) {
        if (o.id === ep.id || epOrder[o.id] >= epOrder[ep.id]) continue;
        const r = o.wireIdxs && o.wireIdxs.length ? o.wireIdxs : activeWires.map((w) => w.idx);
        if (r.indexOf(wIdx) >= 0) { const c = o.connId ? getCompById(o.connId) : null; return c ? (c.name || c.art || "") : ""; }
      }
      return "";
    };
    /** Провода разъёма для его операций: у кабеля, часть жил которого идёт сюда (остальные — на другой разъём или не
     *  задействованы), — столько жил, сколько здесь контактов: по ним считаются терминалы, обжим, монтаж и время.
     *  Контакты — списком без пропусков жил (etk_builder._pins читает «1, 2, 3»). */
    const routedDetail_ = (ep: Endpoint) => {
      const routed = new Set(routedWireIdxs_(ep));
      const entries = activeWires.map((w, pos) => ({ w, pos })).filter((x) => routed.has(x.w.idx));
      const own = (w: WireEntry, base: Record<string, unknown>) => {
        const total = unitCount_(w), here = endUnits_(ep, w);
        if (here === total) return base;
        const qty = Math.max(1, Math.round(Number(w.qty) || 1));
        const { cores: _all, ...rest } = base;
        if (wireCores_(w) <= 1) return { ...rest, qty: here };
        return here % qty === 0 ? { ...rest, cores: here / qty } : { ...rest, qty: 1, cores: here };
      };
      // Экран на контакте разъёма — отдельной строкой «Экран <кабель>»: ему тоже нужен терминал (или пайка) и место в ЭТК.
      const shields = entries.flatMap((x) => {
        const pins = shieldPinsAt_(ep, x.w);
        if (!pins.length) return [];
        const base = wires[x.pos] as { name?: string; art?: string; length?: unknown };
        const name = `Экран ${base.art || base.name || "кабеля"}`;
        return [{ wire: { name, art: name, qty: pins.length, length: base.length }, source: sourceBranch_(ep, x.w.idx), pins: pins.join(", ") }];
      });
      return {
        wires: [...entries.map((x) => own(x.w, wires[x.pos])), ...shields.map((s) => s.wire)],
        sources: [...entries.map((x) => sourceBranch_(ep, x.w.idx)), ...shields.map((s) => s.source)],
        pins: [...entries.map((x) => wirePinsAt_(ep, x.w).join(", ")), ...shields.map((s) => s.pins)],
      };
    };
    const epSnap = (ep: Endpoint | null) => {
      const conn = ep && ep.connId ? getCompById(ep.connId) : null;
      const term = ep && ep.termId ? getCompById(ep.termId) : null;
      return {
        connArt: conn ? (conn.art || conn.name || "") : "", connName: conn ? (conn.name || "") : "",
        termArt: term ? (term.art || term.name || "") : "", termName: term ? (term.name || "") : "",
        sdrTmpl: ep ? ep.sdrTmpl : null, double: ep ? !!ep.double : false, perTerm: ep ? epPer_(ep) : 2,
        ...(ep && !ep.double && epDoublePins_(ep).length ? { doublePins: epDoublePins_(ep) } : {}),
        fold: ep ? !!ep.fold && isComplex_() : false, label: ep ? (ep.label || "") : "",
      };
    };
    // Припуск на свивку — до операций: провода разъёмов (routedDetail_) берут уже свитую длину.
    const twist = {
      enabled: S.twist.enabled, mode: S.twist.mode, pairs: getTwistPairs(), wireIndices: twistWireIndices_(),
      pitch: (S.twist.pitch || "").trim(), wireDia: (twistDiaValue() || "").trim(),
    };
    applyTwistAllowance_(wires, twist);
    const welded = spliceWelded_();
    const links = connections_().list;
    const caseLinks = shieldCaseLinks_();
    const specs = getActiveOps();
    // «Сложная сборка»: схема ПФ генератора — по операциям, что уйдут в сборку (с шаблоном), номерами после своего порядка.
    const route = isComplex_() ? complexRoute_(specs.filter((spec) => templateIdFor(spec))) : null;
    // Несколько партий резки с обжимом — у каждой в ЭТК свой терминал в названии (etk_builder: «обжим SYM-001T-P0.6»).
    const crimpBatches = specs.filter((spec) => spec.type === "cutWireCrimp").length > 1;
    /** Концы «× N» и заливки: провода всех концов (одинаковые строки — суммой) и таблица — строка на провод конца. */
    const endRows_ = (eps: Endpoint[]) => {
      const merged = new Map<string, Record<string, unknown>>();
      const rows: Array<{ epId: string; label: string; wire: string; pin: string; other?: string }> = [];
      // Другой конец провода (правила 5): «X7:3» — разъём и контакт, куда идёт эта жила; обозначение со стороной, если оно такое же,
      // как у этого конца (КД «Xn → Xn»). Жила без пары (нет второго конца в соединениях) — без поля.
      let unclear = 0;
      const rowSig = new Map<object, string>();
      let unknownSig = 0;
      const entriesOf = (ep: Endpoint) => { const routed = new Set(routedWireIdxs_(ep)); return activeWires.filter((x) => routed.has(x.idx)); };
      const showFar = (e: Endpoint, label: string) => (far: { end: string; label: string; pin: number }) => {
        const farEp = S.endpoints.find((x) => endKey_(x) === far.end);
        const name = far.label || endNameOf_(far.end, lettersAB_());
        const shown = farEp && (name === (e.label || "").trim() || name === label.replace(/ \(.\)$/, "")) && farEp.side !== e.side ? `${name} (${endRu_(farEp.side)})` : name;
        return `${shown}:${far.pin}`;
      };
      // Одно обозначение у концов разных сторон (КД «Xn → Xn», заливка обеих сторон) — со стороной: «X1 (А)», иначе в таблице
      // два «X1» читались бы одним концом на два провода.
      const own = (e: Endpoint) => (e.label || "").trim() || endName_(e);
      const twice = new Set(eps.map(own).filter((name, i, all) => all.indexOf(name) !== i));
      eps.forEach((e) => {
        const det = routedDetail_(e);
        const label = twice.has(own(e)) ? `${own(e)} (${endRu_(e.side)})` : own(e);
        det.wires.forEach((w0, i) => {
          const w = w0 as Record<string, unknown>;
          const { qty, ...same } = w;
          const key = JSON.stringify(same);
          const was = merged.get(key);
          merged.set(key, was ? { ...was, qty: (Number(was.qty) || 0) + (Number(qty) || 0) } : { ...w });
          const wire = String(w.art || w.name || "");
          const pins = String(det.pins[i] || "").split(/,\s*/).filter(Boolean);
          const n = Math.max(1, Math.round(Number(qty) || 1));
          // Подпись жилы для общей чашки (resolveOtherEnds_): жилы взаимозаменяемы, только если равны и известны цвет, цепь, длина и ветвь, откуда
          // они идут. Провод в одну жилу — по своим полям; многожильный кабель — по цвету и цепи именно этой жилы (по контакту); цвета или жилы
          // не определить — подпись у каждой строки своя, «любой из …» не говорится.
          const entry = i < entriesOf(e).length ? entriesOf(e)[i] : null;
          const source = String(det.sources[i] ?? "");
          const { idx: _own, ...plain } = same as Record<string, unknown>;
          const sigOf = (pin: string): string => !entry ? `unknown:${unknownSig++}` : coreSig_({
            plain, source, cores: wireCores_(entry), coreColors: entry.coreColors || [], nets: entry.nets || [],
            coreAtPin: topologyOn_() ? null : corePinsOf_(e, entry.idx).flatMap((p, k) => (p === Number(pin) && !isShieldPos_(entry, k) ? [k] : [])),
          }, () => `unknown:${unknownSig++}`);
          const add = (pin: string) => { const row = { epId: e.id, label, wire, pin }; rows.push(row); rowSig.set(row, sigOf(pin)); };
          if (pins.length === n && n > 1) pins.forEach(add);
          else add(pins.join(", "));
        });
        // Другой конец — по связи этого провода и контакта (resolveOtherEnds_): общая чашка и жила на двух концах не путаются.
        if (sheetRules_()) {
          const mine = rows.filter((r) => r.epId === e.id);
          resolveOtherEnds_(endKey_(e), mine.map((r) => ({ wire: r.wire, pin: r.pin, sig: rowSig.get(r) })), links, showFar(e, label)).forEach((item, i) => {
            if (item.other) mine[i].other = item.other;
            if (item.unclear) unclear++;
          });
        }
      });
      return { wires: [...merged.values()], rows, unclear };
    };
    const ops = specs.map((spec) => {
      const row = opRow(spec);
      const op: Record<string, unknown> = {
        type: spec.type, opKey: spec.opKey, templateId: row.templateId, opNum: row.matched ? (row.matched.opNumber || "") : "",
        ...(spec.shrinkMaterials ? { shrinkMaterials: spec.shrinkMaterials } : {}),
        ...(spec.housingOn ? { housingOn: spec.housingOn } : {}),
        tPrep: canonNumber_(row.times.tPrep), tOp: canonNumber_(row.times.tOp), tMachine: canonNumber_(row.times.tMachine),
        // Сложная сборка: своё название операции («Надеть ТТК X2 «I3» — ТТК 8/2») — в блоке схемы ПФ ЭТК вместо имени карты.
        // «Межплатная» по правилам 3 (G4): то же — лист ЭТК называет операции по делу («Надеть ТУТ на провод»), не «Монтаж».
        ...((route || (S.tab === "inter" && groupRules_())) && spec.label ? { label: spec.label } : {}),
        ...(topologyOn_() ? { dependsOn: spec.dependsOn || [], ...(spec.physicalEnds ? { physicalEnds: spec.physicalEnds } : {}),
          ...(spec.tubePlacement ? { tubePlacement: spec.tubePlacement } : {}), ...(spec.spliceIds ? { spliceIds: spec.spliceIds } : {}) } : {}),
      };
      if (spec.wireIdxs) {
        const set = new Set(spec.wireIdxs);
        // Партия берёт из строки «Кабели» только свои жилы (провод ×2: одна жила — к SYM, другая — к SHF).
        const own = (w: WireEntry, wire: Record<string, unknown>) => {
          if (spec.wireUnits?.[w.idx] === undefined) return wire;
          // Physical preparation counts individual cores, not whole multi-core cables.
          if (topologyOn_() && spec.physicalEnds) {
            const { cores: _cores, ...unit } = wire;
            return { ...unit, qty: spec.wireUnits[w.idx] };
          }
          return { ...wire, qty: spec.wireUnits[w.idx] };
        };
        op.wires = activeWires.map((w, pos) => ({ w, pos })).filter((x) => set.has(x.w.idx)).map((x) => own(x.w, wires[x.pos]));
        if (spec.strip) op.strip = spec.strip;
        if (spec.laserMark && (spec.type === "cutWire" || spec.type === "cutWireStrip")) op.laserMark = spec.laserMark;
        // Резка с разделкой на роторе: станок по Ø кабеля (etk_builder оставляет в карте только его).
        const machine = spec.type === "cutWireStrip" && spec.machine ? Object.values(COAX_MACHINES).find((m) => m.model === spec.machine) : null;
        if (machine) op.machine = { model: machine.model, inventory: machine.inventory, name: machine.name };
        // B06: какую карту просило правило (CUT_CABLE+Nstrip) — etk_builder пишет в документ, если стоит другая.
        if (spec.type === "cutWireStrip" && spec.tmplWant) op.cardWant = spec.tmplWant;
      }
      if (["cutTut", "insTut", "heatTut", "endCap", "foldCore", "stripCable"].includes(spec.type)) {
        op.tutArt = spec.tutArt || ""; op.tutName = spec.tutName || ""; op.tutCount = spec.tutCount || 0;
        if (spec.shieldNote) op.shieldNote = spec.shieldNote;
        if (spec.harness) op.harness = true;
        if (spec.tubeLen) op.tubeLen = spec.tubeLen;
        if (/^(?:insSpl|heatSpl)\d*$/.test(spec.opKey) && welded) op.spliceWeld = true;
        if (spec.tutSegs) op.tutSegs = spec.tutSegs;
        if (spec.markTube) op.markTube = true;
        if (spec.wireMarks) { op.wireMarks = true; if (spec.markTexts) op.markTexts = spec.markTexts; if (spec.markDist) op.markDist = spec.markDist; if (spec.markMedia) op.markMedia = spec.markMedia; }
        if (spec.kdPrint) { op.kdPrint = true; op.marks = spec.marks; if (spec.markTexts) op.markTexts = spec.markTexts; }
        // «Надеть метки» (10.12, G09): метки, что надевает операция, — сервер кладёт их таблицей мест (fields.markPlaces).
        if (spec.type === "insTut" && spec.markTube && spec.marks?.length) op.marks = spec.marks;
        // Печать меток состава (ревью 10.12): TP80E — метки (сервер даёт печати fields.marks) и надписи; маркиратор — надписи очереди.
        if (spec.type === "cutTut" && spec.opKey === "cutMark" && !spec.kdPrint && !spec.wireMarks) {
          if (spec.marks?.length) op.marks = spec.marks;
          if (spec.markTexts?.length) op.markTexts = spec.markTexts;
        }
        // Резка оплётки ветвей (CUT_NEYLON): отрезки — по `tutParts`, материал в метрах — у этой операции.
        if (spec.type === "cutTut" && spec.wrapKind) op.wrapKind = spec.wrapKind;
        if (spec.tutParts) op.tutParts = spec.tutParts;
        if (spec.coverMm) op.coverMm = spec.coverMm;
      }
      if (spec.type === "insWrap") {
        op.wrapArt = spec.wrapArt; op.wrapName = spec.wrapName; op.wrapLen = spec.wrapLen; op.wrapKind = spec.wrapKind;
        if (spec.wrapFix) op.wrapFix = spec.wrapFix;
        if (spec.wrapCut) op.wrapCut = true;
        if (spec.trunkGap) op.trunkGap = spec.trunkGap;
      }
      if (spec.type === "insMark") { op.marks = spec.marks; if (spec.markPhase) op.markPhase = spec.markPhase; }
      if (spec.tin) op.tin = true;
      if (spec.type === "splice" || spec.type === "insHousing") op.units = spec.units || 1;
      if (spec.type === "insHousing" && spec.housingParts?.length) op.housingParts = spec.housingParts;
      // Свивка ветви или группы сростков — своих пар (без числа — все пары формы, как раньше).
      if (spec.type === "twist" && spec.units) op.units = spec.units;
      // …и только свои пары в ЭТК (поле «Свивка»: число, провода); шаг — общий, формы.
      if (spec.type === "twist" && spec.twistPairs?.length) op.twistPairs = spec.twistPairs;
      if (spec.branch) op.branch = spec.branch;
      // Сростки: способ и гильзы из состава (ленточный обжим — его материал) с числом сростков на каждую.
      if (spec.type === "splice") {
        op.method = splMethod_();
        op.sleeves = spec.sleeveItems
          ?? spliceSleeves_().items.map((x) => ({ art: x.comp.art || x.comp.name || "", name: x.comp.name || x.comp.art || "", count: x.count }));
      }
      if (spec.opKey === "stripTail" || spec.opKey.startsWith("stripLug") || (spec.physicalEnds && spec.strip)) op.strip = spec.strip;
      if (spec.lugArts) op.lugArts = spec.lugArts;
      // Опрессовка наконечников хвостов: провод — строкой на каждый со своим числом концов (= наконечников), наконечник —
      // как терминал конца (etk_builder: комплектующие, нормы и аппликатор из справочника по артикулу).
      if (spec.lugEnds) {
        const lug = lugByArt(lugRecs_(), spec.termArt || "");
        const comp = lug ? lugComp_(lug) : null;
        op.side = spec.side;
        op.ep = { connArt: "", connName: "", termArt: spec.termArt || "", termName: spec.endMaterial?.name || comp?.name || (lug ? `Наконечник ${lug.type}` : ""),
          sdrTmpl: null, double: false, perTerm: 2, fold: false, label: "свободные концы" };
        op.wires = spec.lugEnds.flatMap((x) => {
          const pos = activeWires.findIndex((w) => w.idx === x.idx);
          if (pos < 0) return [];
          const { cores: _cores, ...wire } = wires[pos] as Record<string, unknown>;
          return [{ ...wire, qty: x.units }];
        });
      }
      // Зачистка жил USB-кабеля под пайку (владелец 26.10, «3–4 мм»): длина доходит до ЭТК строкой «Зачистка жил» своей стороны
      // (поле `coreA`/`coreB`, как у кабеля в оболочке); длины оболочки у этой операции нет — её снимает резка.
      if (spec.strip && /^stripCores/.test(spec.opKey) && /^STRIP_CABLE_usb/.test(spec.tmplHint || "")) {
        const s = spec.strip;
        op.strip = { a: s.a, lenA: "", b: s.b, lenB: "", ...(s.a ? { coreA: s.lenA } : {}), ...(s.b ? { coreB: s.lenB } : {}) };
      }
      // Лужение хвостов: провода хвостов (номера в `wires` карты) и число концов.
      if (spec.type === "tin" && spec.units) {
        const set = new Set(spec.wireIdxs || []);
        op.units = spec.units;
        op.wireIdxs = activeWires.flatMap((w, pos) => (set.has(w.idx) ? [pos] : []));
      }
      // Нитяной бандаж (G1 → контракт сборщика ЭТК, T2): места, где, от торца, нить из строки состава.
      if (spec.type === "lace") {
        op.places = spec.places || 1; op.end = spec.laceEnd || "";
        if (spec.distanceMm) op.distanceMm = spec.distanceMm;
        if (spec.laceNoDistance) op.laceNoDistance = true;
        if (spec.material) op.material = spec.material;
        if (spec.cover) op.cover = spec.cover;
      }
      // Заливка компаундом (G3 → контракт сборщика ЭТК): места и компаунд — строка состава целиком.
      if (spec.type === "pot") {
        op.places = spec.places || 1;
        if (spec.material) op.material = spec.material;
      }
      if (spec.type === "seal") { op.sealArt = spec.sealArt; op.sealName = spec.sealName; op.sealQty = spec.sealQty; op.sealPlaces = spec.sealPlaces; }
      // Усадка трубки стороны (поверх разъёма, на месте разделки) — со своей стороной: ПФ на сервере и ключ операции ЭТК
      // (две усадки сторон А и В иначе совпадали и сборка ЭТК отказывала).
      if (spec.type === "heatTut" && spec.side && /^heat(Shr|Js|Tut[AB]$)/.test(spec.opKey)) op.side = spec.side;
      // Партия на нескольких разъёмах стороны — в подписи все они («5, I3, A6: обжаты терминалы SYM-001T-P0.6»).
      const batchSnap = (id: string, ids?: string[]) => {
        const snap = epSnap(epById_(id));
        if (!ids || ids.length < 2) return snap;
        const labels = ids.map((x) => epById_(x)).filter((e): e is Endpoint => !!e).map((e) => (e.label || "").trim() || endName_(e));
        return { ...snap, label: labels.join(", ") };
      };
      if (spec.crimpEpId) { op.side = spec.side; op.ep = batchSnap(spec.crimpEpId, spec.crimpEpIds); }
      // Обжим обеих сторон: `ep` — сторона А, `epB` — сторона В (etk_builder: терминалы обеих сторон в комплектующих).
      if (spec.crimpEpIdB) op.epB = batchSnap(spec.crimpEpIdB, spec.crimpEpIdsB);
      if (spec.type === "cutWireCrimp" && crimpBatches) op.crimpBatch = true;
      if (spec.epId) {
        const ep = epById_(spec.epId)!;
        op.side = spec.side; op.firstTerm = !!spec.firstTerm; op.ep = epSnap(ep);
        // ТУТ на чашки этого разъёма (G2, правила 17.12): своя трубка и длина её отрезка — рисунок листа пайки берёт их отсюда.
        if (spec.type === "solderConn" && newRules_() && isComplex_() && !ep.tutOff) {
          const tube = solderTutOf_(ep), own = (ep.tutLen || "").trim(), lens = tube ? cupLens_.get(tube.id) || [] : [];
          if (tube) op.cupTube = { art: tube.art || tube.name || "", name: tube.name || tube.art || "", len: own || (lens.length === 1 ? lens[0] : "") };
        }
        // Оплётки экранов на контакты (G4 → контракт сборщика `shieldBundle`): контакты и способ словами листа.
        const bundle = spec.type === "solderConn" ? shieldBundle_(ep) : null;
        if (bundle && bundle.braids > 0) op.shieldBundle = { contacts: bundle.contacts, method: SHIELD_METHOD_TEXT_[bundle.method] };
        if (spec.type === "solderConn" && groupRules_() && housingOn_(ep) && splitHood_(ep)) op.hoodSplit = true;
        if (spec.type === "insHousing" && spec.hoodSplit) op.hoodSplit = true;
        if (spec.type === "insHousing" && spec.hoodPlain) op.hoodPlain = true;
        if (spec.type === "insHousing" && spec.braidContacts) op.braidContacts = spec.braidContacts;
        if (topologyOn_()) {
          op.epId = ep.id;
          op.physicalEnds = activeWires.flatMap((w) => physicalPinsAt_(ep, w).map((p) => p.end));
        }
        const det = routedDetail_(ep);
        op.wires = det.wires; op.wireSources = det.sources;
        if (det.pins.some(Boolean)) op.pins = det.pins;
        if (links.length) op.epKey = endKey_(ep);
      } else if (spec.epIds?.length) {
        // «× N» (G3 → контракт сборщика ЭТК): разъём — первого конца, провода всех концов (одинаковые строки — суммой),
        // таблица концов — строка на провод конца: обозначение по чертежу, провод, контакт. `epKey` нет: связи — у таблицы.
        const eps = spec.epIds.map(epById_).filter((e): e is Endpoint => !!e);
        op.side = spec.side; op.firstTerm = !!spec.firstTerm;
        op.ep = { ...epSnap(eps[0] || null), label: eps.map((e) => (e.label || "").trim() || endName_(e)).join(", ") };
        op.epIds = spec.epIds; op.units = spec.epIds.length;
        const { wires: merged, rows, unclear } = endRows_(eps);
        op.wires = merged;
        op.groupEnds = rows;
        if (unclear) op.otherUnclear = unclear;
        // Рисунок «× N» (одна чашка, провод, зачистка, трубка): длина зачистки под пайку и ТУТ на чашки — первого конца
        // (у концов группы они одинаковы).
        const first = eps[0];
        if (spec.type === "solderConn" && first) {
          op.stripMm = solderStripMm_(first);
          if (!first.tutOff) {
            const tube = solderTutOf_(first), own = (first.tutLen || "").trim(), lens = tube ? cupLens_.get(tube.id) || [] : [];
            if (tube) op.cupTube = { art: tube.art || tube.name || "", name: tube.name || tube.art || "", len: own || (lens.length === 1 ? lens[0] : "") };
          }
        }
      }
      // Заливка (G3): залитые концы — та же таблица концов, что у «× N» (обозначение, провод, контакт).
      if (spec.type === "pot" && spec.potEnds?.length) {
        const potRows = endRows_(spec.potEnds.map(epById_).filter((e): e is Endpoint => !!e));
        op.groupEnds = potRows.rows;
        if (potRows.unclear) op.otherUnclear = potRows.unclear;
      }
      return op;
    });
    const tin = { enabled: !sideB && S.tin.enabled, wireIndices: tinWireIndices_(), stripLen: (S.tin.stripLen || "").trim() };
    const otpA = !!(epA && epA.otp), otpB = !!(epB && epB.otp);
    const tinOn = !sideB && S.tin.enabled && tinWireIndices_().length > 0;
    const stripSides = { a: !!(termA && otpA), b: !!(termB && otpB) || tinOn };
    const tinStripLen = (S.tin.stripLen || "").trim();
    const dashless = (v: string) => (v === "—" ? "" : v);
    // Общая разделка. Есть в сборке резка без своей зачистки — станок ставят по ней: одно число; строки базы его не называют — сборка остановлена (openStrip_). Нет
    // такой резки — разделку печатает один лист сростков, его читает человек: длина первой строки базы, как она записана.
    const common = (ep: Endpoint) => {
      const { wires, cut } = commonWires_(ep, specs);
      return cut && endsTab_() ? dashless(epStripFor_(ep, true, wires)) : (ep.stripLen || "").trim() || (findTerRecord_(getCompById(ep.termId)?.art)?.strip || "").trim();
    };
    const strip = {
      a: stripSides.a, b: stripSides.b,
      lenA: stripSides.a ? common(epA!) : "",
      lenB: !stripSides.b ? "" : (sideB && termB && otpB ? common(epB!) : tinStripLen),
    };
    const bigAssembly = S.endpoints.filter((e) => e.connId || e.termId).length > 2;
    return {
      tab: S.tab, assemblyIndex: findKey(/индекс/i), assemblyName: findKey(/наименование/i), partQty: partQtyFromInfo_(),
      bigAssembly, wires, twist, tin, strip, ops, ...(links.length ? { connections: links } : {}),
      // Экран на корпус (10.12): etk_builder добавляет строки «экран → корпус А1» в таблицу соединений ЭТК.
      ...(caseLinks.length ? { caseLinks } : {}),
      ...(topologyOn_() ? { topologyVersion: 1, physicalConnections: physicalConnections_() } : {}),
      ...(topologyOn_() && S.topology?.tubes ? { tubePlacements: S.topology.tubes.map((t) => ({ ...t, material: topologyMaterial_(t.material) })) } : {}),
      ...(route ? { route } : {}),
      ...(S.opOrder?.length ? { opOrder: S.opOrder } : {}),
      // Выбор маркировки проводов — в рецепт: новая КБ проекта начнёт с него (GET /api/techcards/generator-mark-defaults).
      // Выключенная («нет») тоже: «последний выбор» проекта — буквально (ревью 20.11). Форма без поля (до 26.10) — без него.
      ...(isComplex_() && S.wireMarks ? { wireMarks: savedWireMarks(S.wireMarks) } : {}),
      ...usedColorHex_(wires),
    };
  }
  /** Свои цвета, которые реально стоят на жилах: уходят в карту, чтобы чертёж и ЭТК нарисовали их без формы. */
  function usedColorHex_(wires: Array<{ coreColors?: string[] }>): { colorHex?: Record<string, string> } {
    const used = new Set(wires.flatMap((w) => w.coreColors || []).map((c) => c.trim().toLowerCase()));
    const picked = Object.entries(S.colorHex || {}).filter(([name]) => used.has(name));
    return picked.length ? { colorHex: Object.fromEntries(picked) } : {};
  }
  function fakraTemplateProblem_(): string {
    if (S.tab !== "coax") return "";
    return getActiveOpsCoax_().filter((spec) => ((isFakra_() && (spec.side || S.coax.fakraCutStrip))
      || spec.markMaterial === "tape" || spec.protective || spec.connColor || spec.type === "coaxPinCrimp") && !templateIdFor(spec))
      .map((spec) => `Нет специализированной карты ${spec.tmplHint} для операции «${spec.label}» — создание сборки остановлено.`).join("\n");
  }
  /** Больше двух концов FAKRA / HFM в составе новой карты: одного кабеля из них не собрать, а длина в карте была бы суммой всех. */
  function fakraHarnessProblem_(): string {
    const fk = S.tab === "coax" && S.coax.fakraTwoEnds ? coaxFakra_() : null;
    return fk?.extra ? `В этой КБ больше двух концов FAKRA — это жгут: в составе их ${fk.ends.length + fk.extra}, а карта собирает один кабель с двумя концами. Разделите КБ по кабелям или уберите из состава повтор строк.` : "";
  }
  /** FAKRA/HFM: лишние концы, детали без главной, метки по умолчанию, длина кабеля HFM и нерешённая герметизация. */
  function fakraWarnings_(): string[] {
    const w: string[] = [];
    const fk = coaxFakra_();
    if (fk?.extra) w.push(`В составе ${fk.extra + 2} конца FAKRA/HFM, в карте два (${bothRu_()}) — лишние строки состава (дубль?) не учтены.`);
    (fk?.orphans || []).forEach((art) => w.push(`Деталь «${art}» без своего разъёма в составе — в операции не вошла.`));
    getActiveOpsFakra_().filter((spec) => !spec.side && !pickTemplateForOp_(spec)).forEach((spec) => w.push(`Нет карты операции «${spec.label}» в библиотеке — операции не будет в «Создать».`));
    if (S.coax.tutEnabled && bomTut_() && !comps().some((x) => /маркировк/i.test(x.type || ""))) w.push("В составе нет строки «Маркировка» — ТУТ под метки нарезан на 3 по КД, сверьте.");
    if (newHfm_() && !hfmChannels_()) w.push(`Числа каналов в БД.КОАКС нет, взято ${coaxCables_()} — сверьте с КД.`);
    if (coaxCables_() > 1) w.push(`Кабелей ${coaxCables_()}: длина одного — метраж состава, делённый на ${coaxCables_()}; сверьте с КД.`);
    if (getActiveOpsFakra_().some((spec) => spec.noTooling)) w.push("Оснастка установки уплотнителя и крышки прямого FAKRA не определена: требуется инструкция MA_59V111.");
    return w;
  }
  function bomWarnings_(cfg: Record<string, unknown>) {
    const w: string[] = [];
    if (!cfg.assemblyName) w.push("Не указано наименование изделия — последний лист не переименуется.");
    if (S.lenFromCalc) w.push("Длины проводов взяты из расчёта (в наименовании сборки их нет) — сверьте с КД.");
    ((cfg.wires as Array<{ art?: string; name?: string; length: number }>) || []).forEach((x, i) => {
      if (!(x.length > 0)) w.push("Кабель " + (i + 1) + " (" + (x.art || x.name || "—") + "): не указана длина — норма резки уйдёт пустой.");
    });
    if (isComplex_()) {
      // Гильзы состава (НШВ) ждут сростка: не выбранная ни в одном сростке и сросток без гильзы — видно до сборки.
      const sl = spliceSleeves_();
      const used = new Set([...sl.items.map((x) => x.comp.id), ...S.endpoints.map((e) => e.termId).filter(Boolean)]);
      spliceSleeveComps_().filter((c) => !used.has(c.id)).forEach((c) => w.push(`Гильза «${c.art || c.name}» из состава не выбрана ни в одном сростке.`));
      if (spliceSleeveComps_().length) sl.missing.forEach((label) => w.push(`Сростки (${label}): не выбрана гильза из состава.`));
      // Наконечники свободных концов: провод без наконечника — без опрессовки; наконечник не из состава — его нет в КБ.
      tailLugPlan_().forEach((r) => {
        const wire = r.comp ? (r.comp.art || r.comp.name) : "провод";
        if (!r.lug) { w.push(`Свободные концы «${wire}»: ${r.problem} — опрессовки не будет.`); return; }
        if (!r.stripFromDb) w.push(`Наконечник «${lugArt(r.lug)}»: длины зачистки нет в БД — взята «Зачистка хвоста» ${r.strip} мм.`);
        if (!lugComp_(r.lug)) w.push(`Наконечника «${lugArt(r.lug)}» нет в составе — добавьте его в состав КБ.`);
      });
    }
    if (cfg.mode === "coax") {
      const cx = (cfg.coax || {}) as { cableLength?: unknown; sideA?: { article: string; type: string } | null; sideB?: { article: string; type: string } | null };
      if (!cx.cableLength) w.push("Не указана длина кабеля — норма резки будет пустой.");
      else if (S.coax.lengthBasis !== "finished" && S.coaxLenFrom) w.push(`Длина кабеля взята из ${S.coaxLenFrom === "calc" ? "расчёта" : "состава"} (в наименовании сборки её нет) — сверьте с КД.`);
      ([["A", cx.sideA], ["B", cx.sideB]] as const).forEach(([s, sd]) => {
        if (sd && sd.article && !sd.type) w.push("Сторона " + (lettersAB_() ? endRu_(s) : s) + ": разъём «" + sd.article + "» не найден в БД.КОАКС — размеры/время не подтянутся.");
      });
      if (isFakra_()) w.push(...fakraWarnings_());
      if (S.coax.markMaterial === "tape" && coaxMarkDefaults(comps()).tape)
        w.push("Лента маркировки в составе не расходуется: это расходник маркиратора ZCUT-RT660 (ОБ.102).");
      if (S.coax.serialMark && S.coax.markMaterial === "tape" && S.coax.markProtect && !S.coax.labelProfile)
        w.push(`Профиль этикетки не выбран — прозрачная ТУТ по ${COAX_PROTECTIVE_TUT_LENGTHS.middle} мм, а не «этикетка + 10 мм».`);
      if (coaxMarkDefaults(comps()).conflict && S.coax.connColor?.method !== "none" && !S.coax.connColor?.color)
        w.push("В составе несколько цветов маркер-краски — выберите цвет маркировки разъёмов.");
      if (S.coax.connColor?.method !== "none" && S.coax.connColor && !S.coax.connColor.color)
        w.push("Не выбран цвет маркировки разъёмов — цветовая операция не создана.");
    }
    return w;
  }
  /** generate(): проверки перед отправкой. error — стоп, warnings — спросить подтверждение. */
  function twistDiaWarnings_() {
    const line = (names: string[], text: string) => (names.length ? ["• Свивка: " + names.map((n) => "«" + n + "»").join(", ") + " — " + text + " (поле «Ø провода»)"] : []);
    return line(twistDiaMissing_(), WIRE_DIA_MISSING_).concat(line(twistDiaOld_(), WIRE_DIA_OLD_));
  }
  /** Числовые поля формы, которые сейчас идут в сборку: подпись поля (как на экране) и введённый текст. Скрытые
   *  переключателем поля в сборку не идут и не проверяются. */
  /** Числовые поля формы, которые сейчас идут в сборку: подпись поля (как `aria-label` на экране), введённый текст и
   *  правило числа. Скрытые переключателем поля в сборку не идут и не проверяются. */
  /** Числовые поля формы: `label` — как подписано поле (aria-label), `key` — имя поля (`name`), по которому форма его находит,
   *  когда подпись меняется с правилами карты (буква стороны). */
  function numberFields_(): Array<{ label: string; text: unknown; rule?: NumberRule; key?: string }> {
    const f: Array<{ label: string; text: unknown; rule?: NumberRule; key?: string }> = [];
    const add = (label: string, text: unknown, rule?: NumberRule, key?: string) => { if (String(text ?? "").trim()) f.push({ label, text, ...(rule ? { rule } : {}), ...(key ? { key } : {}) }); };
    const LEN: NumberRule = { length: true }, INT: NumberRule = { integer: true, min: 1 };
    if (S.tab === "rework") return f;
    if (S.tab === "coax") {
      if (S.coax.lengthBasis === "finished") {
        add("Длина по КД", S.coax.finishedLength, LEN); add("Запас А", S.coax.lPlusA, undefined, COAX_ALLOWANCE_KEY_.A); add(`Запас ${endRu_("B")}`, S.coax.lPlusB, undefined, COAX_ALLOWANCE_KEY_.B);
      } else add("Длина коакс-кабеля", S.coax.len, LEN);
      if (S.coax.tutEnabled) add("Длина ТУТ", S.coax.tutLen);
    } else {
      if (!isComplex_() && !S.advancedLength) add("Длина по чертежу", S.sharedLengthText, LEN);
      S.wires.forEach((w, n) => {
        if (!w.compId) return;
        if ((S.advancedLength || isComplex_()) && w.length) add(`Длина кабеля ${n + 1}`, ruNum_(w.length), LEN);
        add(`Разделка кабеля ${n + 1}`, w.jacket);
        if (w.jacketShrink && (w.jacketShrink.A || w.jacketShrink.B)) add(`Длина трубки на срез оболочки, кабель ${n + 1}`, w.jacketShrink.len);
      });
      S.endpoints.forEach((ep) => {
        // Подпись поля — с ключом («Зачистка В1»), по ней форма находит поле; человеку её называет fieldText_ («Зачистка Б1»).
        const name = endKey_(ep);
        const here = wiresAt_(ep);
        if (ep.method === "crimp") {
          const own = (ep.stripLen || "").trim(), takes = takes_().filter((take) => take.ep.id === ep.id), taken = takes.length > 0 || commonStripEps_().includes(ep);
          if (ep.termId || taken) add(`Зачистка ${name}`, own);
          // Своей длины нет — сборка возьмёт длину терминала из БД.ТЕР: слова вместо неё не уходят ни станку, ни человеку.
          const base = own || !taken ? [] : takes.length ? takes.map((take) => cutterStrip_(epStripLen_(ep, take.wires))) : [cutterStrip_(epStripLen_(ep))];
          new Set(base.filter((len) => len !== "—")).forEach((len) => add(`Зачистка ${name}`, len));
          if (here.some((w) => jacketedAt_(ep, w))) add(`Разделка оболочки ${name}`, ep.jacket);
        } else {
          const coax = here.some(isCoaxWire_);
          add(`Разделка оболочки ${name}`, ep.jacket); if (coax) add(`Оплётка ${name}`, ep.shieldStrip);
          add(`${coax ? "Диэлектрик" : "Зачистка"} ${name}`, solderStripText_(ep), usbCores_(ep) ? { range: true } : undefined); add(`Припуск на пайку ${name}`, ep.solderAllow);
          if (!ep.tutOff) add(`Длина ТУТ ${name}`, ep.tutLen);
        }
        if (ep.shrinkOn) add(`Длина термоусадки поверх разъёма ${name}`, ep.shrinkLen);
        if (isComplex_()) { add(`Ветвь по КД ${name}, мм`, ep.kdBranch); if (S.wrap.enabled) add(`Оплётка ветви ${name}, отрезок`, ep.braidLen); }
      });
      if (S.freeStrip.enabled) add("Длина зачистки свободных концов", S.freeStrip.len);
      if (S.tin.enabled) add("Зачистка под лужение", S.tin.stripLen);
      if (isComplex_() && tailModeOf(S) === "cap") add("Отрезок трубки на свободный конец", S.cap.len);
      if (isComplex_() && (tailModeOf(S) === "tin" || tailModeOf(S) === "lug")) add("Зачистка хвоста", S.tailTin?.strip);
      if (isComplex_() && S.spl.enabled) { add("Трубка сростка, длина", S.spl.tut); add("Зачистка под сросток", S.spl.strip); add("Сростков на изделие", S.spl.count, INT); }
      if (S.twist.enabled) { add("Шаг свивки", S.twist.pitch); add("Z0", S.twist.z0); add("Ø провода", S.twist.dia); }
      if (S.hs.enabled) S.hs.rows.forEach((row) => { const c = getCompById(row.compId); const name = c ? c.art || c.name : row.compId; add(`${name}: отрезок`, row.len); add(`${name}: отрезков на изделие`, row.cnt, INT); });
      if (S.wrap.enabled) S.wrap.slots.forEach((slot, i) => {
        if (!slot.mat) return;
        add(i ? `Длина на изделие, слой ${i + 1}` : "Длина на изделие", slot.len);
        if (slot.fix === "spots") { add(`Точек фиксации слоя ${i + 1}`, slot.points, INT); add(`Шаг точек слоя ${i + 1}`, slot.step); }
      });
      if (S.wireMarks?.enabled) { add("Длина метки", S.wireMarks.len); add("Расстояние метки от конца", S.wireMarks.dist); }
    }
    if (S.mark) S.markRows.forEach((row, i) => {
      if (row.place === "dist") add(`Расстояние от конца ${i + 1}`, row.mm);
      // «Длина трубки» метки — не одно число: по КД бывает диапазон «10–15» (markLength берёт верхнее), её не проверяем.
      add(`На изделие ${i + 1}`, row.qty);
    });
    getActiveOps().forEach((spec) => {
      const row = opRow(spec);
      if (!row.templateId) return;
      add(`Подготовка, сек: ${spec.label}`, row.times.tPrep); add(`Операция, сек/шт: ${spec.label}`, row.times.tOp); add(`Машинное, сек/шт: ${spec.label}`, row.times.tMachine);
    });
    return f;
  }
  /** Первое поле с неверным числом: «Поле «Длина по чертежу»: «150,5,» — не число…». */
  /** Подпись поля формы (aria-label, по ней поле находится) — словами для людей: ключ конца этой формы — его именем
   *  («Зачистка В1» → «Зачистка Б1» по правилам 7). Часть после «:» (название операции, провод) не трогается. */
  function fieldText_(label: string): string {
    const [head, ...rest] = label.split(":");
    const words = head.split(/(?=[ ,])/).map((word) => {
      const ep = S.endpoints.find((e) => word === ` ${endKey_(e)}`);
      return ep ? ` ${endName_(ep)}` : word;
    });
    return [words.join(""), ...rest].join(":");
  }
  function numberFieldProblem_(): { field: string; error: string; fieldKey?: string } | null {
    for (const { label, text, rule, key } of numberFields_()) {
      const error = numberInputProblem_(text, rule);
      if (error) return { field: label, error: `Поле «${fieldText_(label)}»: ${error}.`, ...(key ? { fieldKey: key } : {}) };
    }
    for (const ep of S.endpoints) {
      const open = openStrip_(ep), field = `Зачистка ${endKey_(ep)}`, base = "поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу";
      // Число поля — на весь разъём: проводам разного сечения оно досталось бы одно на всех, поэтому советовать его без оговорки нельзя.
      if (open) return { field, error: `Поле «${fieldText_(field)}»: ${open}. ${wiresAt_(ep).length < 2 ? `Введите длину в это поле — или ${base}.`
        : `Длина из этого поля пойдёт всем проводам разъёма: вводите её, только если она подходит каждому. Иначе ${openTake_(ep)?.apart ? "соберите карту на вкладке «Ручная сборка»" : base}.`}` };
    }
    // Длину наконечника свободного конца даёт справочник, своего поля у неё нет: поправить её можно только там (или взять другой наконечник).
    const row = tailLugPlan_().find((r) => r.open || (r.stripFromDb && numberInputProblem_(r.strip)));
    return row ? { field: `Наконечник — ${row.comp?.art || row.comp?.name || "—"}`, error: row.open
      ? `Длина зачистки наконечника: ${row.open}. Выберите другой наконечник — или поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.`
      : `Наконечник «${lugArt(row.lug!)}»: длина зачистки в справочнике — «${row.stripBase}», а не число. Исправьте её в строке наконечника.` } : null;
  }
  /** Почему длину зачистки не взять: «в БД.ТЕР несколько строк «X» (30–26 AWG — 2,0–2,5 мм; 24–22 AWG — 3,0–3,5 мм), и какая из них для провода «…», по сечению не
   *  определить». `one` — есть ли длина у одного провода: тогда провода разные, а `common` у них одно. */
  function rowsApart_(art: string, rows: readonly TerRec[], wires: readonly WireEntry[], one: (w: WireEntry) => boolean = () => false, common = "операция у них одна"): string {
    const listed = rows.map((row) => { const strip = (row.strip || "").trim(); return `${rowSizes(row)} — ${strip ? `${strip.replace(/(\d)\s*[-–—]\s*(?=\d)/g, "$1–")} мм` : "не записано"}`; }).join("; ");
    const names = [...new Set(wires.map((w) => { const c = getCompById(w.compId), size = sectionAt_(w); return `«${c?.art || c?.name || "—"}»${size.awg || size.mm2 ? "" : " (сечение не известно)"}`; }))].join(", ");
    return `в БД.ТЕР несколько строк «${art}» (${listed}), и ${!wires.length ? "какая из них нужна, не определить: проводов у разъёма нет"
      : wires.every(one) ? `проводам ${names} нужны разные, а ${common}` : `какая из них для ${wires.length > 1 ? "проводов" : "провода"} ${names}, по сечению не определить`}`;
  }
  /** Длина зачистки, которую конец отдаёт сборке, а база её не называет: строки терминала на разные сечения дают этим проводам разную. "" — длина есть (своя или из базы)
   *  либо её никто не берёт. */
  function openStrip_(ep: Endpoint): string {
    const take = openTake_(ep), art = getCompById(ep.termId)?.art || "";
    return take ? rowsApart_(art, terRowsOf_(art), take.wires, () => take.apart, take.common ? "общая разделка сборки одна — она на листе каждой резки без своей зачистки" : undefined) : "";
  }
  /** Кто берёт у конца длину, которой база не называет; `apart` — каждому проводу в отдельности она известна, но у них она разная. */
  function openTake_(ep: Endpoint): { wires: readonly WireEntry[]; common?: boolean; apart: boolean } | null {
    if (ep.method !== "crimp" || (ep.stripLen || "").trim()) return null;
    const open = (take: { by: string; wires: readonly WireEntry[] }) => baseStrip_(ep, take.by !== "hand", take.wires) === null;
    const take = takes_().find((item) => item.ep.id === ep.id && item.by !== "shown" && open(item));
    return take ? { wires: take.wires, common: take.common, apart: take.wires.length > 1 && take.wires.every((w) => !open({ ...take, wires: [w] })) } : null;
  }
  /** Обжимные контакты и провода состава, которых нет ни в одной операции сборки: «SXH-001T-P0.6 × 8 — контакт»,
   *  «НВ4 0,5 × 1,2 — провод» (обход 08.12: ЭТК 713К.4 выдавалась без опрессовки, а на «Сложной сборке» без выбранного кабеля —
   *  без резки). Контакт «вошёл» только в опрессовку (`prsTerm`, резка с обжимом `cutWireCrimp`, гильза сростка): «Монтаж в
   *  разъём» берёт с собой только корпус (etk_builder), терминал без карты опрессовки в ЭТК не попадает. Строка «Клемма» без
   *  записи в БД.ТЕР (WAGO, винтовая) — тоже сюда. Гильзы сростков — у них своё предупреждение. Коакс и доработка не проверяются. */
  function unusedKitRows_(cfg: Record<string, unknown>): string[] {
    if (S.tab !== "inter" && S.tab !== "complex") return [];
    const terms = new Set<string>(), wires = new Set<string>();
    const take = (into: Set<string>, art: unknown) => { if (art) into.add(normalizeArt_(String(art))); };
    ((cfg.ops as Array<Record<string, unknown>>) || []).filter((op) => op.templateId).forEach((op) => {
      if (op.type === "prsTerm" || op.type === "cutWireCrimp") {
        take(terms, op.termArt);
        [op.ep, op.epB].forEach((ep) => take(terms, (ep as { termArt?: string } | undefined)?.termArt));
      }
      ((op.sleeves as Array<{ art?: string }>) || []).forEach((x) => take(terms, x.art));
      ((op.wires as Array<{ art?: string; name?: string }>) || []).forEach((w) => { take(wires, w.art); take(wires, w.name); });
    });
    const unused = (c: Comp, used: Set<string>) => !isZeroQty_(c.qty) && !used.has(normalizeArt_(c.art || c.name)) && !used.has(normalizeArt_(c.name || ""));
    const line = (c: Comp, kind: string) => `${c.art || c.name}${String(c.qty ?? "").trim() ? ` × ${String(c.qty).replace(".", ",")}` : ""} — ${kind}`;
    const sleeves = new Set(spliceSleeveComps_().map((c) => c.id));
    const termList = bomLists().terms;
    const termRows = termList.filter((c) => !sleeves.has(c.id) && unused(c, terms));
    const klemmas = comps().filter((c) => isKlemmaRow_(c) && !termList.includes(c) && !isZeroQty_(c.qty));
    return [...termRows.map((c) => line(c, isLugComp_(c) ? "наконечник" : "контакт")),
      ...klemmas.map((c) => line(c, "клемма, нет в БД.ТЕР")),
      ...wireComps_().filter((c) => !termRows.includes(c) && !klemmas.includes(c) && unused(c, wires)).map((c) => line(c, "провод"))];
  }
  /** Прочие строки состава (трубки, оплётка, корпуса, материалы — не контакты и не провода), которых нет ни в одной операции
   *  (b9, 17.12; 389К.3: ТВ-40, ТУТ 2/1, лак, нитки, компаунд, корпус DS1045 выпадали молча). Строка «вошла», когда её
   *  артикул или название стоит значением в какой-нибудь операции сборки (материал трубки, оплётки, метки, разъём, корпус…).
   *  Список — до сборки на «Проверке», каждая строка принимается с причиной и остаётся в build_config (`kitNotInOperations`). */
  function unusedOtherRows_(cfg: Record<string, unknown>): string[] {
    // Правила до 17.12: снимок выданной карты без правок — список не меняется (он уходит в build_config).
    if (!newRules_() || (S.tab !== "inter" && S.tab !== "complex")) return [];
    const used = new Set<string>();
    const walk = (value: unknown, depth: number) => {
      if (depth > 6 || value == null) return;
      if (typeof value === "string") { const key = normalizeArt_(value); if (key) used.add(key); return; }
      if (Array.isArray(value)) { value.forEach((item) => walk(item, depth + 1)); return; }
      // ТУТ поверх бандажа (`cover`) — только ссылка на трубку: в сборку она входит отрезками резки, а не этим полем.
      if (typeof value === "object") Object.entries(value as Record<string, unknown>).forEach(([key, item]) => { if (key !== "cover") walk(item, depth + 1); });
    };
    walk(cfg.ops, 0);
    // Разъёмы и корпуса — по выбору разъёма в форме: монтаж в разъём несёт корпус в ЭТК сам (etk_builder).
    S.endpoints.forEach((ep) => { const c = ep.connId ? getCompById(ep.connId) : null; if (c) { used.add(normalizeArt_(c.art || "")); used.add(normalizeArt_(c.name || "")); } });
    const terms = new Set(bomLists().terms.map((c) => c.id)), wires = new Set(wireComps_().map((c) => c.id));
    const sleeves = new Set(spliceSleeveComps_().map((c) => c.id));
    return comps().filter((c) => !terms.has(c.id) && !wires.has(c.id) && !sleeves.has(c.id) && !isKlemmaRow_(c) && !isZeroQty_(c.qty)
      && !used.has(normalizeArt_(c.art || c.name || "")) && !used.has(normalizeArt_(c.name || "")))
      .map((c) => `${c.art || c.name}${String(c.qty ?? "").trim() ? ` × ${String(c.qty).replace(".", ",")}` : ""} — ${(c.type || "").trim().toLowerCase() || "позиция состава"}`);
  }
  /** Перевод карты на правила 17.12 (1462): ПОЛНЫЙ список того, что изменится, — обе версии правил на текущей форме. Сборка
   *  (все поля операций, ПФ, стрелки, соединения — каждое отличие строкой; трубки — с операцией и разъёмом, как их называет
   *  карта), новые и ушедшие предупреждения, состав вне операций. Форма на новых правилах или не «Межплатная»/«Сложная» — пусто.
   *  `path` — где отличие в build_config (проверка полноты: каждое отличие сборки — строка здесь). */
  function rulesDiff_(): RulesChange[] {
    if (!rulesBehind_() || (S.tab !== "inter" && S.tab !== "complex")) return [];
    const converted = convertRules_(S), next = makeGen(D, converted);
    // Те же новые правила, но с прежними буквами концов: отличие сборки, которого нет у неё, — только смена букв (правила 7),
    // в окне — одной строкой «Буквы концов провода», а не переименованием каждой операции.
    const plain = makeGen(D, converted, { oldLetters: true });
    let before: Record<string, unknown>, after: Record<string, unknown>, warnBefore: string[] = [], warnAfter: string[] = [], unused: string[] = [];
    let opsBefore: OpSpec[] = [], opsAfter: OpSpec[] = [], opsPlain: OpSpec[] = [];
    let lettersBefore: unknown, lettersAfter: unknown, realPaths = new Set<string>();
    try {
      const { genRules: _was, endLetters: lb, ...own } = buildConfig();
      before = own;
      const { genRules: _rules, endLetters: la, ...rest } = next.buildConfig();
      after = rest;
      const { genRules: _plainRules, endLetters: _plainLetters, ...plainCfg } = plain.buildConfig();
      realPaths = new Set(configDiff_(before, plainCfg).map((row) => row.path));
      lettersBefore = lb; lettersAfter = la;
      opsBefore = getActiveOps(); opsAfter = next.getActiveOps(); opsPlain = plain.getActiveOps();
    } catch { return []; }
    const letterPaths: string[] = [];
    const names = new Map(opsBefore.map((o) => [o.opKey, o.label]));
    const plainLabel = new Map(opsPlain.map((o) => [o.opKey, o.label]));
    // «Межплатная» по правилам 3 пишет названия операций в сборку (G4), прежние правила — нет: лист ЭТК называет
    // операцию по нему, а не по карте; другое название — переименование с прежним названием формы.
    const LABEL_ROW = "Названия операций в листе ЭТК — по форме, не по карте";
    const labelled = configDiff_(before, after, names, endLetterRu_("B", !!lettersAfter)).filter((row) => {
      if (lettersBefore === lettersAfter || realPaths.has(row.path)) return true;
      letterPaths.push(row.path);
      return false;
    }).map((row) => {
      const key = /^ops\.\[(.+)\]\.label$/.exec(row.path)?.[1];
      if (!key || row.before !== "" || !names.has(key)) return row;
      // Та же подпись, но с новой буквой конца — та же строка: смену букв называет строка букв.
      return names.get(key) === row.after || names.get(key) === plainLabel.get(key) ? { ...row, what: LABEL_ROW } : { ...row, before: names.get(key) || "" };
    });
    // Те же названия, что на форме, — одной строкой на все операции (места — в `paths`).
    const same = labelled.filter((row) => row.what === LABEL_ROW);
    const letterRows: RulesChange[] = lettersBefore === lettersAfter ? [] : [{ what: "Буквы концов провода в подписях",
      before: lettersBefore ? "А и Б" : "А и В", after: lettersAfter ? "А и Б" : "А и В", path: "endLetters", paths: ["endLetters", ...letterPaths] }];
    // Надпись метки — то, что напечатают на трубке: своей строкой, а не внутри «букв концов» (`path` пустой — место в них уже названо).
    const printed = (title: string, where: string, n: number, was: string[], will: string[]) => {
      const list = (texts: string[]) => { const all = [...new Set(texts)]; return `${all.slice(0, 6).join(", ")}${all.length > 6 ? ` … ещё ${all.length - 6}` : ""}`; };
      if (n) letterRows.push({ what: `${title} — ${n} ${pluralRu(n, "метка", "метки", "меток")} (печатается на ${where})`, before: list(was), after: list(will), path: "" });
    };
    if (letterRows.length && S.mark) {
      const at = S.markRows.flatMap((row, i) => (row.text !== converted.markRows[i].text ? [i] : []));
      printed("Надпись на метке", "трубке", at.length, at.map((i) => S.markRows[i].text.trim()), at.map((i) => converted.markRows[i].text));
    }
    // Метки на проводах берут надпись метки разъёма («XS1.1 to В1.2»): её смена печатается и на проводе.
    if (letterRows.length) {
      const less = (a: string[], b: string[]) => { const rest = [...b]; return a.filter((text) => { const i = rest.indexOf(text); if (i >= 0) rest.splice(i, 1); return i < 0; }); };
      const was = wirePrints_(opsBefore), will = wirePrints_(opsAfter), gone = less(was, will), came = less(will, was);
      printed("Маркировка проводов", "проводе", gone.length, gone, came);
    }
    const cfgRows = [...letterRows, ...labelled.filter((row) => row.what !== LABEL_ROW),
      ...(same.length ? [{ what: LABEL_ROW, before: "", after: `${same.length} ${same.length === 1 ? "операция" : same.length < 5 ? "операции" : "операций"}`,
        path: same[0].path, paths: same.map((row) => row.path) }] : [])];
    // Название операции, которого нет в сборке (операция без карточки — в ЭТК не идёт, в списке формы есть), — тоже строкой.
    const told = new Set([...cfgRows.map((r) => r.path), ...letterPaths].filter((p) => p.startsWith("ops.") && p.endsWith(".label")).map((p) => p.split(".")[1]));
    // Переименование только буквой конца — в строке букв, не отдельно.
    const renamed = opsAfter.filter((o) => !told.has(`[${o.opKey}]`) && names.has(o.opKey) && names.get(o.opKey) !== o.label && plainLabel.get(o.opKey) !== names.get(o.opKey))
      .map((o) => ({ what: "Название операции", before: names.get(o.opKey) || "", after: o.label, path: "" }));
    let unusedBefore: string[] = [];
    try { const v = validate(); warnBefore = v.error ? [] : v.warnings.filter((w) => !UNAVAILABLE_RULES_RE_.test(w)); unusedBefore = v.unusedOther || []; } catch { /* предупреждения не посчитались */ }
    try { const v = next.validate(); warnAfter = v.error ? [] : v.warnings.filter((w) => !UNAVAILABLE_RULES_RE_.test(w)); unused = v.unusedOther || []; } catch { /* то же */ }
    // Предупреждения, отличные только буквой конца (тот же порядок у сборки с прежними буквами), — в строке букв.
    if (lettersBefore !== lettersAfter) {
      let warnPlain: string[] = [];
      try { const v = plain.validate(); warnPlain = v.error ? [] : v.warnings.filter((w) => !UNAVAILABLE_RULES_RE_.test(w)); } catch { /* то же */ }
      if (warnPlain.length === warnAfter.length) warnAfter = warnAfter.map((w, i) => (warnBefore.includes(warnPlain[i]) ? warnPlain[i] : w));
    }
    // Одни названия операций в листе (G4) — не повод предлагать перевод: сборка и ЭТК иначе те же.
    if (cfgRows.every((row) => row.what === LABEL_ROW) && !renamed.length && warnAfter.every((w) => warnBefore.includes(w))
      && warnBefore.every((w) => warnAfter.includes(w)) && unused.every((line) => unusedBefore.includes(line)) && unusedBefore.every((line) => unused.includes(line))) return [];
    return [...mergeRulesRows_(cfgRows), ...renamed, ...warnAfter.filter((w) => !warnBefore.includes(w)).map((w) => ({ what: "Новое предупреждение", before: "", after: w, path: "" })),
      ...warnBefore.filter((w) => !warnAfter.includes(w)).map((w) => ({ what: "Предупреждение уйдёт", before: w, after: "", path: "" })),
      // Состав вне операций — только разница: у карты версии 2 тот же список уже есть (и принят) — его не повторять.
      ...unused.filter((line) => !unusedBefore.includes(line)).map((line) => ({ what: "Состав вне операций (в сборку, принять с причиной)", before: "", after: line, path: "kitNotInOperations" })),
      ...unusedBefore.filter((line) => !unused.includes(line)).map((line) => ({ what: "Состав вне операций — войдёт в операции", before: line, after: "", path: "kitNotInOperations" }))];
  }
  function validate(): { cfg: Record<string, unknown>; error: string; warnings: string[]; field?: string; fieldKey?: string; unusedKit?: string[]; unusedOther?: string[] } {
    const problems = topologyProblems_();
    if (problems.length) return { cfg: {} as Record<string, unknown>, error: problems.join("\n"), warnings: [] as string[] };
    const numberProblem = numberFieldProblem_();
    if (numberProblem) return { cfg: {}, error: numberProblem.error, field: numberProblem.field, ...(numberProblem.fieldKey ? { fieldKey: numberProblem.fieldKey } : {}), warnings: [] };
    const harnessProblem = fakraHarnessProblem_();
    if (harnessProblem) return { cfg: {} as Record<string, unknown>, error: harnessProblem, warnings: [] as string[] };
    if (S.tab === "coax" && S.coax.connColor && S.coax.connColor.method !== "none" && !S.coax.connColor.color.trim()) {
      return { cfg: {} as Record<string, unknown>, error: coaxMarkDefaults(comps()).conflict
        ? "В составе несколько цветов маркера-краски — выберите цвет." : "Укажите цвет маркировки разъёмов.", warnings: [] as string[] };
    }
    if (S.tab === "coax" && (S.coax.markMaterial === "tape" || (!isFakra_() && S.coax.serialMark))) {
      const defaults = coaxMarkDefaults(comps());
      const materialProblem = S.coax.markProtect && !defaults.protect
        ? `В составе нет прозрачной ТУТ для защиты ${S.coax.markMaterial === "tape" ? "этикеток" : "маркировочной трубки"} — добавьте её в состав или выключите «Прозрачная ТУТ поверх».`
        : S.coax.serialMark && !S.coax.marks?.some((mark) => mark.serial) ? "Включите «Заводской номер на изделии» заново: метки номера нет."
        : !S.coax.marks?.length || S.coax.marks.some((mark) => !mark.text.trim() || !["A", "B", "middle"].includes(mark.place) || !(mark.minMm >= 100))
          ? "Задайте надписи и места этикеток: не ближе 100 мм от разъёма." : "";
      if (materialProblem) return { cfg: {} as Record<string, unknown>, error: materialProblem, warnings: [] as string[] };
    }
    // 708К. КБ11–14 (04.12): метки заданы, а носитель «трубка» без заводского номера ни одной операцией их не печатает —
    // ЭТК теряла метки, а прозрачная ТУТ становилась обычной. Стоп, пока метки не попадут в операцию печати.
    if (S.tab === "coax" && S.coax.marks?.some((mark) => mark.text.trim()) && !getActiveOps().some((op) => op.coaxMarks?.length))
      return { cfg: {} as Record<string, unknown>, error: isFakra_() ? COAX_MARKS_UNPRINTED_FAKRA_ : COAX_MARKS_UNPRINTED_, warnings: [] as string[] };
    const lengthProblem = S.tab === "coax" ? coaxLengthProblem(S.coax, endRu_("B")) : "";
    if (lengthProblem) return { cfg: {} as Record<string, unknown>, error: lengthProblem, warnings: [lengthProblem] };
    const missingCards = fakraTemplateProblem_();
    if (missingCards) return { cfg: {} as Record<string, unknown>, error: missingCards, warnings: [] as string[] };
    let cfg: Record<string, unknown>;
    try { cfg = buildConfig(); } catch (e) {
      if (!S.topology) throw e;
      return { cfg: {} as Record<string, unknown>, error: e instanceof Error ? e.message : String(e), warnings: [] as string[] };
    }
    if (S.tab === "rework") return { cfg, error: reworkProblem_(), warnings: [] as string[] };
    // «Норма заказчика (КД)» коакса, которую не прочитать, — стоп до остальных проверок (сервер тоже ответит 422).
    const custProblem = S.tab === "coax" && S.coax.sideB && S.coax.vswrMode !== "none" ? coaxVswrCustProblem(S.coax.vswrCust) : "";
    if (custProblem) return { cfg, error: custProblem, warnings: [] as string[] };
    const ops = (cfg.ops as Array<{ templateId: string; type: string }>).filter((o) => o.templateId);
    if (topologyOn_() && ops.length !== (cfg.ops as unknown[]).length) return { cfg, error: "Для всех операций физической топологии должны быть выбраны шаблоны.", warnings: [] as string[] };
    if (!ops.length) return { cfg, error: "Выберите шаблон хотя бы для одной операции.", warnings: [] as string[] };
    const twistCheck = twistProblems_();
    if (twistCheck.error) return { cfg, error: twistCheck.error, warnings: [] };
    const hasCut = ops.some((o) => /^cutWire/.test(o.type));
    if (hasCut) {
      if (!S.advancedLength && !isComplex_() && !sharedLength()) return { cfg, error: LENGTH_MISSING_, field: "Длина по чертежу", warnings: [] };
      const noLength = (cfg.wires as Array<{ length: number }>).findIndex((w) => !w.length);
      if ((S.advancedLength || isComplex_()) && noLength >= 0)
        return { cfg, error: `Укажите длину кабеля ${noLength + 1} — поле «Длина по чертежу» в строке кабеля, блок «Кабели».`, field: `Длина кабеля ${noLength + 1}`, warnings: [] };
    }
    const laceStop = isComplex_() && newRules_() ? laceProblem_(lace_(), comps()) : "";
    if (laceStop) return { cfg, error: laceStop, warnings: [] };
    const potStop = potProblem_();
    if (potStop) return { cfg, error: potStop, warnings: [] };
    const finalCfg = { ...cfg, ops };
    return { cfg: finalCfg, error: "", unusedKit: unusedKitRows_(finalCfg), unusedOther: unusedOtherRows_(finalCfg), warnings: checkTerminalFit_().concat(bomWarnings_(cfg), connections_().warnings, twistDiaWarnings_(), twistCheck.warnings,
      markPhaseConflicts_(), kdMarkDiaWarnings_(), markSerialPrinterWarnings_(), rotaryMachineWarnings_(), cableCardWarnings_(), coreColorWarnings_(), pinoutWarnings_(), solderTutWarnings_(), designationWarnings_(), trunkWarnings(), sampleReserveWarnings_(), housingWarnings_(), potWarnings_(), archivedDraftWarnings_(), borrowedSolderWarnings_(), rulesUnavailableWarnings_(), tapeMachineWarnings_()) };
  }

  return {
    physicalAt_, physicalPinsAt_, physicalConnections_, topologyProblems_, sharedContacts_, wiringGaps_,
    getCompById, bomLists, wireComps_, wireCores_, isJacketedCable_, activeWires_, routedWireIdxs_, connections_, shieldCaseLinks_, cableCardWarnings_, pinoutWarnings_, endpointsOnSide_,
    cableRecOf_, cableSimilarOf_, usbEnd_, usbCores_, solderStripText_, isUlMulticore_, wireScreened_, isCoaxWire_, shieldBundle_, shieldMethodOpen_, crimpCutEpBlock_, unitCount_, coreColors_, refCoreColors_, coreColorWarnings_, corePinsOf_, endUnits_, cableEnds_, shieldCount_, isShieldPos_, shieldPinsAt_,
    endpointOrdinal_, epPer_, epDoublePins_, epStripLen_, stripTaker_, findTerRecord_, terLookup_, similarTerminals_, terRowsOf_, terStrips_, openStrip_, lugStrip_, endStripByHand_, lugTooEarly_, isComplex_, lugTypes_, tailLugType_, tailLugPlan_, crimpCutSides_, crimpCutSideNote_, crimpCutEnabled_, crimpCutSideSelected_, batchWires_,
    crimpCutTin_, crimpCutMinWires_, crimpTinNoApplicator_, crimpCutBatchNote_, crimpCutBatchLines_, checkTerminalFit_,
    cutLengthInfo, sharedLength, getLengthAdjustment_, twistWireIndices_, tinWireIndices_, getTwistPairs, twistProblems_, autoDetectTwistPairs,
    twistGeom_, twistDiaValue, twistDiaMissing_, twistDiaOld_, twistNote, complexWarning, isComplexKit_, isCoaxAssembly_, coaxFakra_, coaxCables_, hfmChannels_, coaxFakraMarks_, getActiveOpsFakra_, coaxBomConnectors_, coaxBomCable_, coaxBomCableComp_,
    endName_, fieldText_, coaxBomTut_, coaxCableDiaLookup_, matchCoaxRec_, coaxInfo, coaxMachineAuto_, coaxMachine_, coaxShieldOf_, coaxCableOuterMm_, getActiveOps, templateIdFor, stickTemplates, opRow, buildConfig, validate,
    wireMarkList_, wireMarkTubeOptions_, wireMarkTubeChoices_, wireMarkTubeNote_, wireMarkTube_, wireMarkDia_, wireMarkCrimpNote_, harnessSleeveComps_, rjEndsInBom_, hsDefaultOn_, hsComp_, hsRowSkip_, hsTubeOptions_, markComps_, bomTut_, solderTutPick_, rulesDiff_, newRules_, designationWarnings_, shrinkCandidates_, defaultShrinkComp_, shrinkOf_,
    defaultJacketShrinkComp_, cableJacketShrink_, jacketShrinkItems_, freeJacketShrinkComp_, housingOn_, housingDefault_, sleeveWarning_,
    /** Разъёмы сторон для меток: обозначение (подпись разъёма, иначе имя А1/В1, по правилам 7 — А1/Б1) и артикул. */
    kdMarkTubeMm_, kdMarkDiaWarnings_, rotaryMachineWarnings_, markPrinter_, markConnectors_: () => (["A", "B"] as Side[]).flatMap((side) => endpointsOnSide_(side).filter((e) => e.connId).map((e) => {
      const conn = getCompById(e.connId);
      // Имя для людей (метка печатается в ЭТК: «Разъём Б1»); поиск конца по метке понимает и ключ, и имя (kdMarkEp_).
      // `key` — ключ конца, когда имя без обозначения по чертежу отличается от него («Б1» при ключе «В1», правила 7).
      const own = (e.label || "").trim(), name = markName_(e), key = endKey_(e);
      return { ...(!own && key !== name ? { key } : {}), name, art: conn ? conn.art || conn.name || "" : "" };
    })), asmLenFromName_, calcCutLengths_, freeEnds_,
    wireQtyFromTerms_: (wires: Comp[]) => {
      // Кабель в оболочке (жил больше одной по наименованию или по записи БД.ПРОВ): терминалы — по жилам, не по кабелям.
      if (wires.length !== 1 || cableCoresFromName_(`${wires[0].name || ""} ${wires[0].art || ""}`) > 1 || (cableRecOf_(wires[0])?.cores || 0) > 1) return 0;
      const conns = bomLists().conns.filter((c) => !/корпус|housing/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`));
      if (!conns.length || conns.some((c) => detectSolderConn_(c.art || c.name, c.title))) return 0;
      const terms = getByTypes(TERMINAL_TYPES_).reduce((n, c) => n + qtyNum(c), 0);
      const sides = conns.reduce((n, c) => n + (qtyNum(c) || 1), 0) >= 2 ? 2 : 1;
      const n = terms / sides;
      return terms > 0 && Number.isInteger(n) ? n : 0;
    },
    detectSolderConn_, rjCableCat_,
    // Правила G3: компаунд — не герметик (он у «Заливки компаундом»), и узнаётся также по названию из справочника.
    sealComps: () => comps().filter((c) => SEAL_RE_.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`) && !(groupRules_() && isCompound_(c))),
    compoundComps: () => compoundRows_(comps()), pot_, potEndList_, potWarnings_, potAuto_, groupRules_, rulesBehind_,
    /** Трубки заделки и сростка: вся термоусадка состава — ТУТ и ТТК (владелец 16.10: «ТТК 3/1мм» в списке), по Ø. */
    capTubes: () => byTubeDia_(shrinkCandidates_()),
    /** Трубка заделки, которую засев ставит сам: только ТУТ (как до 16.10 — засев старых карт не меняется). */
    capSeedTubes_: () => byTubeDia_(comps().filter((c) => /тут|термоусад/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`))),
    splMethod_, spliceSleeveComps_, spliceSlots_, spliceRows_, spliceSizes_, spliceSleeveOf_, spliceSleeves_, tailEnds_, bomWarnings_,
    braidEp_, braidLenDefault_, trunkSlots_, trunkWarnings, comps, laceCoverUsed_, branchSide_, autoBranchSide_, connRowIds_, housingPartsAt_, housingRules_, solderCard_, housingWarnings_, rm2Card_, solderConnRows_, shrinkLayers_,
    /** Схема ПФ «Сложной сборки» по текущему списку операций (до номеров ЭТК); другие вкладки — null. */
    pfGraph: (): PfGraph | null => { if (!isComplex_()) return null; getActiveOps(); return graph_; },
    wrapCandidates: () => {
      const re = new RegExp(/лент|оплет|оплёт|рукав|braid|sleeve|wrap|/.source + PROTECT_TUBE_RE_.source, "i");
      const hit = (c: Comp) => re.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`) || isBraidComp_(c);
      // Трубка ПВХ и гофра — в выборе слоя, но не подставляются сами: кембрик в составе бывает и под метки, и на жилу.
      const sleeve = (c: Comp) => (isPvcText_(compText_(c)) || isCorrugatedText_(compText_(c), c)) && !/маркир/i.test(compText_(c));
      const list = comps().filter((c) => hit(c) || sleeve(c) || /^др/i.test(c.type || "") || shrinkLayerComp_(c));
      const autos = list.filter(hit).filter((c) => !(/медн/i.test(`${c.name || ""} ${c.art || ""}`) && rjCableCat_() === "cat5"));
      return { list, autos };
    },
    guessWrapKind_: (c: Comp | null): WrapKind => (c && !isBraidComp_(c) && /лент|tape/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`) ? "tape" : "braid"),
    sleeveKind_,
    prefillWrapLen_: (c: Comp | null) => { const m = c ? qtyNum(c) : 0; return m > 0 ? String(Math.round(m * 1000)) : ""; },
    num0,
  };
}

export type Gen = ReturnType<typeof makeGen>;

// ── Действия формы (обработчики TcGenInline) над состоянием ─────────────────

/** init(): сидинг из состава — эндпоинты, лента, герметик, заделка, термоусадка/бирки, кабели, свивка, вкладка, лужение. */
export function initState(D: GenData, base: GenState = emptyState()): GenState {
  let S: GenState = { ...base };
  const g0 = makeGen(D, S);
  const { conns, terms } = g0.bomLists();
  // seedEndpointsFromBom_
  const totalConnQty = conns.reduce((s, c) => s + (Number(c.qty) || 1), 0);
  const twoSides = conns.length >= 2 || totalConnQty >= 2;
  const mk = (side: Side, conn: Comp | null, term: Comp | null, n: number): Endpoint => {
    const sdr = conn ? detectSolderConn_(conn.art, conn.title) : null;
    return { id: side.toLowerCase() + n, side, connId: conn ? conn.id : "", method: sdr ? "solder" : "crimp", methodAuto: true, sdrTmpl: sdr,
      termId: term ? term.id : "", wireIdxs: [], otp: false, double: false, label: "", solderStrip: "", tutLen: "" };
  };
  const isHousing = (c: Comp) => /корпус|housing/i.test(`${c.type || ""} ${c.name || ""} ${c.art || ""}`);
  const real = conns.filter((c) => !isHousing(c));
  const pick = real.length ? real : conns;
  const eps: Endpoint[] = [];
  // Наконечники (НШВИ, НКИ, РПИ…) — не терминалы разъёма, когда у разъёма есть свои терминалы или он паяный: их обжимают на
  // свободных концах (сторона В без разъёма) — каждому наконечнику состава своя точка. Без сростков (в засеве их нет)
  // «НШВИ» — наконечник, а не гильза.
  const lugs = terms.filter(isLugComp_);
  const own = terms.filter((c) => !lugs.includes(c));
  const lugOnConn = (conn: Comp | null) => !own.length && lugs.length > 0 && !(conn && detectSolderConn_(conn.art, conn.title));
  const termFor = (conn: Comp | null, i: number) => (own.length ? own[i] || own[0] : lugOnConn(conn) ? lugs[i] || lugs[0] : null) || null;
  if (pick[0] || termFor(pick[0] || null, 0)) eps.push(mk("A", pick[0] || null, termFor(pick[0] || null, 0), 1));
  if (twoSides) eps.push(mk("B", pick[1] || pick[0] || null, termFor(pick[1] || pick[0] || null, 1), 1));
  else if (eps.length) {
    const taken = new Set(eps.map((e) => e.termId));
    lugs.filter((c) => !taken.has(c.id)).forEach((c, i) => eps.push(mk("B", null, c, i + 1)));
  }
  S = { ...S, endpoints: eps, nextEndpointId: eps.length };
  // Клеевая ТТК в составе без обычной ТУТ при паяных разъёмах — термоусадка на корпус разъёма (776К. КБ2–КБ4): на каждый
  // паяный разъём — отрезок, «на пайку» на жилу трубка не надевается. Размер трубки правилу не важен.
  {
    const tut = makeGen(D, S).bomTut_();
    if (tut && /ттк|клеев/i.test(`${tut.name || ""} ${tut.art || ""}`)) {
      S = { ...S, endpoints: S.endpoints.map((e) => (e.method === "solder" && e.connId ? { ...e, shrinkOn: true, shrinkMat: tut.id, tutOff: true, tutOffBySeed: true } : e)) };
    }
  }
  // seedWrapFromBom_
  const { autos } = makeGen(D, S).wrapCandidates();
  if (autos.length) {
    const g = makeGen(D, S);
    S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => {
      const c = autos[i];
      return c ? { mat: c.id, kind: g.guessWrapKind_(c), len: g.prefillWrapLen_(c) } : slot;
    }) } };
  }
  // seedSealFromBom_
  const seals = makeGen(D, S).sealComps();
  if (seals.length) S = { ...S, seal: { enabled: true, mat: seals[0].id, places: String(S.endpoints.filter((e) => e.connId).length || 1) } };
  // seedCapFromBom_
  const tubes = makeGen(D, S).capSeedTubes_();
  if (tubes.length) S = { ...S, cap: { ...S.cap, tut: tubes[0].id } };
  // seedHarnessFromBom_
  {
    const g = makeGen(D, S);
    const hs = g.harnessSleeveComps_();
    const rjEnds = g.rjEndsInBom_();
    const per = rjEnds > 1 ? rjEnds : 1;
    const rows = hs.map((c) => {
      const mm = Math.round((Number(String(c.qty).replace(",", ".")) || 0) * 1000 / per);
      return { compId: c.id, len: mm ? String(mm) : "", cnt: String(per), auto: true };
    });
    // Позиции состава «Маркировка "X" d/dмм» (10.12, G10): таблица меток сразу по строке на позицию — надпись, трубка справочника.
    const markRows = markRowsFromKit(g.markComps_(), D.markMats || [], g.markConnectors_());
    S = { ...S, hs: { enabled: g.hsDefaultOn_(hs, rjEnds), manual: false, rows }, mark: g.markComps_().length > 0, ...(markRows.length ? { markRows } : {}) };
  }
  // setupCoaxFromBom
  {
    const g = makeGen(D, S);
    const cs = g.coaxBomConnectors_();
    // FAKRA/HFM: конец — набор деталей состава (владелец 25.10), стороны А и В — по количеству главной детали.
    const fk = g.coaxFakra_();
    const sideA: CoaxSide = fk ? fk.ends[0] ?? null : cs[0] ? { art: cs[0].art, name: cs[0].name } : null;
    const sideB: CoaxSide = fk ? fk.ends[1] ?? null : cs.length >= 2 ? { art: cs[1].art, name: cs[1].name } : null;
    S = { ...S, coax: { ...S.coax, sideA, sideB, tutEnabled: !!g.bomTut_(), stripB: false, ...(fk ? { fakraTwoEnds: true } : {}) } };
    // У HFM число пишется в форму и единицей: пустое поле новой карты значит «неизвестно» — четыре (coaxCables_).
    const cables = makeGen(D, S).coaxCables_();
    if (cables > 1 || [sideA, sideB].some((end) => end?.kind === "hfm")) S = { ...S, coax: { ...S.coax, cables } };
    const g2 = makeGen(D, S);
    if (!S.coax.len && g2.asmLenFromName_() > 0) {
      const lp = (s: CoaxSide) => {
        if (!s) return 0;
        const r = g2.matchCoaxRec_(s.art, "", ""), v = r ? parseLengthVal_(r.lPlus) : 0;
        return v > 0 ? v : Number(DEFAULT_LEN_MM_);
      };
      S = { ...S, coax: { ...S.coax, len: String(g2.asmLenFromName_() + lp(sideA) + lp(sideB)) } };
    }
    if (!S.coax.len && !(g2.asmLenFromName_() > 0)) {
      // В наименовании длины нет: длина резки из строки CUT_COAX… расчёта, иначе метраж кабеля в составе (м → мм).
      // Это уже длина резки (в наименовании — длина + L+ обоих разъёмов), поэтому L+ не прибавляется.
      const cable = g2.coaxBomCableComp_();
      const fromCalc = cable ? g2.calcCutLengths_([cable])[cable.id] || 0 : 0;
      const fromBom = cable ? Math.round((Number(String(cable.qty).replace(",", ".")) || 0) * 1000) : 0;
      const cables = makeGen(D, S).coaxCables_();
      const mm = fromCalc || Math.round(fromBom / cables);
      if (mm > 0) S = { ...S, coax: { ...S.coax, len: String(mm) }, coaxLenFrom: fromCalc ? "calc" : "bom" };
    }
    S = onCoaxConnChange(D, S, "A");
    if (sideB) S = onCoaxConnChange(D, S, "B");
    if (fk) S = fakraSeed_(D, S);
    if (fk) {
      const patch = coaxReseedPatch(D, S);
      // КСВН у FAKRA / HFM не проверяют — к ВАЦ нет переходников (владелец 19.11). Только засев новой карты: у собранной режим свой.
      S = { ...S, coax: { ...S.coax, ...patch, vswrMode: "none", ...(patch.markMaterial !== "tape" ? { tutLen: S.coax.tutLen } : {}) } };
    }
    const color = coaxMarkDefaults(D.components).connColor;
    if (color.method !== "none") S = { ...S, coax: { ...S.coax, connColor: color } };
  }
  S = autoFillAllWires(D, S);
  S = seedUsbStrip_(D, S);
  // maybeAutoEnableTwist
  {
    const auto = makeGen(D, S).autoDetectTwistPairs();
    if (!S.twist.enabled && auto.length) {
      S = { ...S, twist: { ...S.twist, enabled: true, pairs: auto.map(([a, b]) => ({ a: String(a), b: String(b) })) } };
    }
  }
  const g = makeGen(D, S);
  S = switchGenTab(S, g.isCoaxAssembly_() ? "coax" : g.isComplexKit_() ? "complex" : "inter");
  // «Сложная сборка»: терминал разъёма — по совместимости корпуса с терминалами состава (не нашёлся — как раньше).
  if (S.tab === "complex") S = autoPickTerminals(D, S);
  S = applyCalcTin_(D, S);
  return seedJacketShrink_(D, S);
}

/** Разделка USB-кабеля по концам (владелец 26.10): у паяного USB-разъёма на кабеле в оболочке — оболочка по типу разъёма
 *  (вилка USB-A 15 мм, micro-USB и розетка 10 мм), жилы под пайку 3–4 мм. Только засев пустых полей. */
export function seedUsbStrip_(D: GenData, S: GenState): GenState {
  const g = makeGen(D, S);
  let changed = false;
  const endpoints = S.endpoints.map((e) => {
    const conn = e.method === "solder" && e.connId ? g.getCompById(e.connId) : null;
    if (!conn || !g.usbEnd_(e)) return e;
    const jacket = e.jacket || usbJacketMm_(conn.art, conn.title);
    if (!jacket) return e; // USB-C и разъём без признака пола — прежние размеры
    const next = { ...e, jacket, solderStrip: e.solderStrip || USB_CORE_STRIP_ };
    if (next.jacket !== e.jacket || next.solderStrip !== e.solderStrip) changed = true;
    return next;
  });
  return changed ? { ...S, endpoints } : S;
}

/** «Термоусадка на срез оболочки» новой формы (владелец 15.10): в составе есть ТУТ/ТТК, не занятая другим делом, —
 *  включена у каждого кабеля в оболочке на обеих его сторонах. Только засев: сохранённая форма не переключается. */
export function seedJacketShrink_(D: GenData, S: GenState): GenState {
  const g = makeGen(D, S);
  const comp = g.freeJacketShrinkComp_();
  if (!comp) return S;
  const mat = comp === g.defaultJacketShrinkComp_() ? "" : comp.id;
  let changed = false;
  const wires = S.wires.map((w) => {
    if (!w.compId || w.jacketShrink || !g.isJacketedCable_(w)) return w;
    const sides = (["A", "B"] as Side[]).filter((side) => g.cableEnds_(side).some((x) => x.w.idx === w.idx));
    if (!sides.length) return w;
    changed = true;
    return { ...w, jacketShrink: { A: sides.includes("A"), B: sides.includes("B"), mat, len: "" } };
  });
  return changed ? { ...S, wires } : S;
}

/** Правка «Термоусадки на срез оболочки» строки «Кабели». Пишется только поле кабеля: значения старой формы по сторонам
 *  (`S.jacketShrink`) сначала переносятся во все кабели в оболочке, затем поле формы снимается — ничего не теряется. */
export function setCableJacketShrink(D: GenData, S: GenState, idx: number, patch: Partial<CableJacketShrink>): GenState {
  const g = makeGen(D, S);
  const wires = S.wires.map((w) => {
    const cur = g.cableJacketShrink_(w);
    const base: CableJacketShrink = cur || { A: false, B: false, mat: "", len: "" };
    if (w.idx === idx) return { ...w, jacketShrink: { ...base, ...patch } };
    return cur && !w.jacketShrink ? { ...w, jacketShrink: cur } : w;
  });
  const next: GenState = { ...S, wires };
  delete next.jacketShrink;
  return next;
}

/** Собрана ли карта на «Сложной сборке»: сборка пишет `tab`; конфиг старше — по тому, что пишет только эта вкладка
 *  (как `generator_tab` в etk_builder.py): >2 разъёмов, связи по контактам, сростки/герметизация/складывание, подпись разъёма. */
export function savedComplex(config: unknown): boolean {
  if (!config || typeof config !== "object") return false;
  const c = config as Record<string, unknown>;
  if (c.mode === "manual" || c.mode === "coax") return false;
  const tab = typeof c.tab === "string" ? c.tab.trim() : "";
  if (tab) return tab === "complex";
  const ops = (Array.isArray(c.ops) ? c.ops : []).filter((o): o is Record<string, unknown> => !!o && typeof o === "object");
  const ends = ops.flatMap((o) => [o.ep, o.epB]).filter((e): e is Record<string, unknown> => !!e && typeof e === "object");
  return !!(c.bigAssembly || c.connections || ops.some((o) => ["splice", "seal", "foldCore"].includes(String(o.type)))
    || ends.some((e) => String(e.label ?? "").trim() || e.fold));
}

/** «Способ» сростков: карта операции подбирается заново (выбранная для прежнего способа снимается). */
export function setSplMethod(S: GenState, method: SpliceMethod): GenState {
  if ((S.spl.method || "solder") === method) return S;
  // Группы сростков «Сложной сборки» — splice1, splice2…: их карты подбираются заново тоже.
  const spliceKey = (key: string) => /^splice\d*$/.test(key);
  const selectedTemplates = Object.fromEntries(Object.entries(S.selectedTemplates).filter(([key]) => !spliceKey(key)));
  return { ...S, spl: { ...S.spl, method }, selectedTemplates, manualTemplates: S.manualTemplates.filter((key) => !spliceKey(key)) };
}

/** Способ сростков собранной карты без снимка формы: у операции «Сростки» нет `method` — пайка (карты до 16.10); операции
 *  нет — null (форма берёт засев). */
export function splMethodFromConfig(config: unknown): SpliceMethod | null {
  const ops = config && typeof config === "object" ? (config as { ops?: unknown }).ops : null;
  const op = Array.isArray(ops) ? ops.find((o) => !!o && typeof o === "object" && (o as { type?: unknown }).type === "splice") as { method?: unknown } | undefined : undefined;
  if (!op) return null;
  return op.method === "sleeve" || op.method === "band" || op.method === "ultrasonic" ? op.method : "solder";
}

/** «Свободные концы»: заделка трубкой, зачистка и лужение хвостов, наконечник или ничего. Способы взаимоисключающие:
 *  наконечник заменяет и лужение, и заделку трубкой (конец идёт в клемму, не изолируется). */
export type TailMode = "cap" | "tin" | "lug" | "none";
export const tailModeOf = (S: Pick<GenState, "cap" | "tailTin" | "tailLug">): TailMode =>
  (S.tailLug?.enabled ? "lug" : S.tailTin?.enabled ? "tin" : S.cap.enabled ? "cap" : "none");
export function setTailMode(S: GenState, mode: TailMode): GenState {
  const next: GenState = { ...S, cap: { ...S.cap, enabled: mode === "cap" },
    tailTin: { strip: S.tailTin?.strip ?? TAIL_STRIP_MM_, enabled: mode === "tin" } };
  // Поле наконечника появляется, только когда его выбрали: формы без него сохраняются как раньше.
  if (mode === "lug" || S.tailLug) next.tailLug = { type: S.tailLug?.type ?? "", ...(S.tailLug?.arts ? { arts: S.tailLug.arts } : {}), enabled: mode === "lug" };
  return next;
}

/** Новая карта на «Сложной сборке» (владелец 13.10: «в сложной сборке не нужно автоподбора конфигурации проводов»):
 *  кабели, длины и свивку технолог задаёт сам — засев из состава снимается. Пакетная сборка (tcGenBatch) и пересборка
 *  карты (распиновка прошлой сборки читается по засеянным кабелям) засев сохраняют. */
export function complexByHand(S: GenState): GenState {
  if (S.tab !== "complex") return S;
  return { ...S, wires: [{ idx: 0, compId: "", length: 0, qty: 1 }], nextWireIdx: 1, advancedLength: false, drawingLength: 0, sharedLengthText: "",
    lenFromCalc: false, twist: { ...S.twist, enabled: false, pairs: [], wires: null } };
}

/** Терминалы разъёмов «Сложной сборки» по совместимости с корпусом (terminalPick.ts): у разъёма, терминал которого не
 *  выбран вручную. `pairs` — пары «корпус → терминалы» базы разъёмов. `clear` — у этих разъёмов (или у всех) терминал
 *  снимается, если совместимый не нашёлся (разъём только что выбран), у остальных — остаётся как есть. */
export function autoPickTerminals(D: GenData, S: GenState, pairs?: TerminalPairs, clear: "all" | string | null = null): GenState {
  if (S.tab !== "complex") return S;
  const picks = pickTerminals(makeGen(D, S), S, pairs);
  let next = S;
  S.endpoints.forEach((ep) => {
    if (ep.termAuto === false || ep.method !== "crimp" || !ep.connId) return;
    const want = picks[ep.id] || (clear === "all" || clear === ep.id ? "" : ep.termId);
    if (want === ep.termId) return;
    next = { ...next, selectedTemplates: clearAutoTemplates(next, ep, ["prs", "ins"]),
      endpoints: next.endpoints.map((e) => (e.id === ep.id ? { ...e, termId: want, termAuto: true } : e)) };
  });
  return next;
}

/** FAKRA/HFM: тип пина и экрана по документу изготовителя (пин обжимается, пайка — только у 2FA1; экран — гильза), длина
 *  отрезка ТУТ под метку — метраж ТУТ состава на число меток. Запись БД.КОАКС это не перекрывает: документ главнее. */
export function fakraSeed_(D: GenData, S: GenState): GenState {
  const g = makeGen(D, S);
  let coax = { ...S.coax };
  (["A", "B"] as Side[]).forEach((side) => {
    const e = side === "A" ? S.coax.sideA : S.coax.sideB;
    if (!e?.kind) return;
    coax = { ...coax, [side === "A" ? "pinA" : "pinB"]: e.kind === "bulkhead" ? "пайка" : COAX_PIN_CRIMP, ...(side === "A" ? { shield: "обжим" } : { shieldB: "обжим" }),
      [side === "A" ? "coverA" : "coverB"]: "" };
  });
  const tut = sumCoaxMaterial(D.components, g.bomTut_() ?? undefined);
  const tutM = tut ? Number(String(tut.qty).replace(",", ".")) || 0 : 0;
  if (!coax.tutLen && tutM > 0) coax = { ...coax, tutLen: String(Math.round(tutM * 1000 / (g.coaxFakraMarks_() / g.coaxCables_()))) };
  return { ...S, coax };
}
export function onCoaxConnChange(D: GenData, S: GenState, side: Side): GenState {
  const s = side === "A" ? S.coax.sideA : S.coax.sideB;
  let coax = { ...S.coax };
  if (s) {
    const rec = makeGen(D, S).matchCoaxRec_(s.art, "", "");
    const pinKey = side === "A" ? "pinA" : "pinB";
    if (!(rec && rec.pinType) && /r\s*\/\s*a\b|угл/i.test(`${s.art} ${s.name || ""}`)) coax = { ...coax, [pinKey]: "внутри корпуса" };
    if (rec) {
      if (rec.pinType) coax = { ...coax, [pinKey]: /внутри/i.test(rec.pinType) ? "внутри корпуса" : /обжим/i.test(rec.pinType) ? COAX_PIN_CRIMP
        : COLLET_RE_.test(rec.pinType) ? COAX_PIN_COLLET : "пайка" };
      // Пустой «Тип пина» не значит «пайка»: цанговый центральный контакт (N-111C/8D…) не паяется.
      if (!/внутри/i.test(rec.pinType) && COLLET_RE_.test(rec.centerContact || "")) coax = { ...coax, [pinKey]: COAX_PIN_COLLET };
      // Тип экрана — по записи БД.КОАКС разъёма своей стороны (обжим / пайка / прижим); ручной выбор потом перекрывает.
      const kind = coaxShieldKind_(rec.shieldType);
      if (kind) coax = side === "A" ? { ...coax, shield: kind } : { ...coax, shieldB: kind };
      else if (side === "B") coax = { ...coax, shieldB: "" };
    }
  }
  return syncCoverRow_({ ...S, coax }, side);
}
/** syncCoverRow_: крышка только у углового разъёма, иначе сброс. */
export function syncCoverRow_(S: GenState, side: Side): GenState {
  const angled = (side === "A" ? S.coax.pinA : S.coax.pinB) === "внутри корпуса";
  if (angled) return S;
  return { ...S, coax: { ...S.coax, [side === "A" ? "coverA" : "coverB"]: "" } };
}

export function toggleLengthMode(S: GenState, shared: number): GenState {
  if (!S.advancedLength) {
    return { ...S, advancedLength: true, wires: shared > 0 ? S.wires.map((w) => (w.length ? w : { ...w, length: shared })) : S.wires };
  }
  const first = S.wires.find((w) => w.length > 0);
  // В источнике общая длина берётся в sharedLength (длина реза), но поле «по чертежу» показывает её же.
  return first ? { ...S, advancedLength: false, drawingLength: first.length, sharedLengthText: String(first.length) } : { ...S, advancedLength: false };
}

/** «Сложная сборка» (владелец 14.10): у каждого кабеля своя длина, общего поля нет. Старая карта с общей длиной
 *  открывается с ней в каждой строке без длины — ничего не теряется. */
export function ensureSeparateLengths(S: GenState): GenState {
  if (S.tab !== "complex" || S.advancedLength) return S;
  const shared = Number(S.drawingLength) || Number(String(S.sharedLengthText).replace(",", ".")) || 0;
  return { ...S, advancedLength: true, wires: shared > 0 ? S.wires.map((w) => (w.length ? w : { ...w, length: shared })) : S.wires };
}

/** Копия кабеля (состав, длина, кол-во, жилы, разделка) сразу под исходным. */
export function duplicateWire(S: GenState, idx: number): GenState {
  const at = S.wires.findIndex((w) => w.idx === idx);
  if (at < 0) return S;
  const copy: WireEntry = { ...S.wires[at], idx: S.nextWireIdx };
  return { ...S, wires: [...S.wires.slice(0, at + 1), copy, ...S.wires.slice(at + 1)], nextWireIdx: S.nextWireIdx + 1 };
}

/** «Длину всем ниже»: длина этой строки — в каждую строку ниже, где длина пуста. Заполненные не трогаются. */
export function fillLengthBelow(S: GenState, idx: number): GenState {
  const at = S.wires.findIndex((w) => w.idx === idx);
  const len = at < 0 ? 0 : S.wires[at].length || 0;
  if (len <= 0) return S;
  return { ...S, wires: S.wires.map((w, i) => (i > at && !(w.length > 0) ? { ...w, length: len } : w)) };
}

export function switchGenTab(S: GenState, tab: Tab): GenState {
  let next = S;
  if (tab === "inter" && S.advancedLength) next = toggleLengthMode(S, S.drawingLength);
  return { ...next, tab };
}

/** autoFillAllWires: кабели из состава; длина из наименования сборки, иначе из строк расчёта КБn. */
export function autoFillAllWires(D: GenData, S0: GenState): GenState {
  let S = S0;
  const g = makeGen(D, S);
  const wires = g.wireComps_();
  if (!wires.length) return { ...S, wires: [{ idx: S.nextWireIdx, compId: "", length: 0, qty: 1 }], nextWireIdx: S.nextWireIdx + 1 };
  const asmLen = g.asmLenFromName_();
  if (asmLen > 0 && !S.advancedLength) S = { ...S, drawingLength: asmLen, sharedLengthText: String(asmLen) };
  const normas = wires.map((w) => Number(w.qty) || 0).filter((v) => v > 0);
  const baseNorma = normas.length ? Math.min(...normas) : 0;
  const byTerms = g.wireQtyFromTerms_(wires);
  const calcLen: Record<string, number> = asmLen > 0 ? {} : g.calcCutLengths_(wires);
  let nextIdx = 0;
  const entries: WireEntry[] = [];
  wires.forEach((wire) => {
    const normaM = Number(wire.qty) || 0;
    if (normaM <= 0) return;
    const length = (wire.length || 0) > 0 ? wire.length! : (asmLen || calcLen[wire.id] || 0);
    // Кабель UL 2xxx в оболочке: терминалов по N на сторону — это жилы кабелей, а кабелей столько, сколько их укладывается
    // в норму на изделие (длина неизвестна — один). Владелец 14.10: «UL2575 26AWG» 0,42 м и 4 терминала на разъём →
    // 1 шт × 4 жилы, а не 4 провода.
    const cables = g.isUlMulticore_(wire) ? wireQtyFromNorma_(normaM, baseNorma, length) : 0;
    if (byTerms > 1 && cables > 0 && byTerms > cables && byTerms % cables === 0) {
      entries.push({ idx: nextIdx++, compId: wire.id, length, qty: cables, cores: byTerms / cables });
      return;
    }
    entries.push({ idx: nextIdx++, compId: wire.id, length, qty: byTerms || wireQtyFromNorma_(normaM, baseNorma, length) });
  });
  S = { ...S, wires: entries, nextWireIdx: nextIdx };
  const fromCalc = entries.map((w) => calcLen[w.compId] || 0);
  const lenFromCalc = fromCalc.some(Boolean);
  S = { ...S, lenFromCalc };
  if (lenFromCalc && !S.advancedLength) {
    if (fromCalc.every((l) => l === fromCalc[0])) S = { ...S, drawingLength: fromCalc[0], sharedLengthText: String(fromCalc[0]) };
    else S = toggleLengthMode(S, makeGen(D, S).sharedLength());
  }
  return S;
}

/** applyCalcTin_: строка SDR_tin расчёта включает лужение (только без стороны В), длина из «L=…». */
export function applyCalcTin_(D: GenData, S: GenState): GenState {
  const tin = (D.calcOps || []).find((o) => /^SDR_tin$/i.test(o.code));
  if (!tin || S.tin.enabled || S.endpoints.some((e) => e.side === "B")) return S;
  const m = /L\s*=\s*(\d+(?:[.,]\d+)?)/i.exec(tin.req || "");
  return { ...S, tin: { ...S.tin, enabled: true, stripLen: m ? m[1] : S.tin.stripLen } };
}

export type GrapherGroupIn = {
  compId: string; qty: number; length: number; cores?: number; jacket?: string;
  /** Длина реза из чертежа: длина + поправки концов, вверх до шага (TECHMAP-GRAPHER). */
  cut?: number | null; correctionFrom?: number; correctionTo?: number;
};

/** Есть ли в строках чертежа поправки концов (тех. запас на контакт, владелец 06.10). */
export function grapherHasCorrections(groups: Array<Pick<GrapherGroupIn, "correctionFrom" | "correctionTo">>): boolean {
  return groups.some((g) => (Number(g.correctionFrom) || 0) !== 0 || (Number(g.correctionTo) || 0) !== 0);
}

const mmRu = (value: string | number) => String(Number(value)).replace(".", ",");

/** «по чертежу 300 мм · резка 312 мм (+8/+4)» — обе длины строки чертежа. */
export function grapherLengthText(g: { length_mm: string | number | null; cut_mm: string | number | null; correction_from_mm: string | number; correction_to_mm: string | number }): string {
  if (g.length_mm == null) return "нет длины";
  const a = Number(g.correction_from_mm) || 0, b = Number(g.correction_to_mm) || 0;
  const base = `по чертежу ${mmRu(g.length_mm)} мм`;
  if (!a && !b) return base;
  const sg = (x: number) => (x >= 0 ? "+" : "−") + mmRu(Math.abs(x));
  return `${base} · резка ${g.cut_mm == null ? "—" : mmRu(g.cut_mm)} мм (${sg(a)}/${sg(b)})`;
}

/** Строки чертежа TECHMAP-GRAPHER → «Кабели» (grapherApply_). compId — позиция состава, не найдено — пусто («выбери»).
 *  Поправки концов в чертеже — тех. запас на контакт (владелец 06.10): если они есть, кабели режутся по длине реза
 *  чертежа, а режим «длина реза» отключает наш припуск L+/L− из БД.ТЕР, чтобы запас не посчитался дважды.
 *  Без поправок — как раньше: длина по чертежу и наш припуск. */
export function applyGrapherGroups(S0: GenState, groups: GrapherGroupIn[]): GenState {
  const byCut = grapherHasCorrections(groups);
  let S: GenState = byCut ? { ...S0, measureMode: "cut" } : S0;
  let next = S.nextWireIdx;
  const lengthOf = (g: GrapherGroupIn) => (byCut ? Number(g.cut ?? g.length) || 0 : g.length || 0);
  const wires = groups.map((g) => {
    const w: WireEntry = { idx: next++, compId: g.compId || "", length: lengthOf(g), qty: g.qty };
    if ((g.cores || 0) > 1) w.cores = g.cores;
    if (g.jacket) w.jacket = String(g.jacket);
    return w;
  });
  S = { ...S, wires, nextWireIdx: next };
  const lens = Array.from(new Set(groups.map(lengthOf)));
  if (lens.length === 1 && !S.advancedLength) return { ...S, drawingLength: lens[0], sharedLengthText: lens[0] ? String(lens[0]) : "" };
  if (!S.advancedLength) return { ...S, advancedLength: true };
  return S;
}

export function addEndpoint(S: GenState, side: Side): GenState {
  const ep: Endpoint = { id: "e" + S.nextEndpointId, side, connId: "", method: "crimp", methodAuto: true, sdrTmpl: null, termId: "",
    wireIdxs: [], otp: false, double: false, label: "", solderStrip: "", tutLen: "" };
  return { ...S, endpoints: [...S.endpoints, ep], nextEndpointId: S.nextEndpointId + 1 };
}

function clearAutoTemplates(S: GenState, ep: Endpoint, kinds: Array<"prs" | "ins" | "solder">): Record<string, string> {
  const ord = S.endpoints.filter((e) => e.side === ep.side).findIndex((e) => e.id === ep.id) + 1;
  const selected = { ...S.selectedTemplates };
  kinds.forEach((k) => { const key = endpointOpKey_(ep.side, ord, k); if (!S.manualTemplates.includes(key)) delete selected[key]; });
  return selected;
}

export function updateEndpoint(D: GenData, S: GenState, id: string, patch: Partial<Endpoint>): GenState {
  const ep = S.endpoints.find((e) => e.id === id);
  if (!ep) return S;
  let next: Endpoint = { ...ep, ...patch };
  // Ручной tutOff снимает пометку засева; выключение засеянной термоусадки возвращает трубку на пайку (только то, что поставил засев).
  if ("tutOff" in patch) next = { ...next, tutOffBySeed: false };
  else if (patch.shrinkOn === false && ep.tutOffBySeed) next = { ...next, tutOff: false, tutOffBySeed: false };
  let selectedTemplates = S.selectedTemplates;
  if ("connId" in patch) {
    if (ep.methodAuto) {
      const comp = D.components.find((c) => c.id === patch.connId) || null;
      const sdr = comp ? detectSolderConn_(comp.art, comp.title) : null;
      next = { ...next, method: sdr ? "solder" : "crimp", sdrTmpl: sdr };
    }
    selectedTemplates = clearAutoTemplates(S, ep, ["prs", "ins", "solder"]);
  }
  if ("method" in patch) {
    next = { ...next, methodAuto: false };
    if (patch.method === "solder" && !next.sdrTmpl) {
      const comp = D.components.find((c) => c.id === next.connId) || null;
      next = { ...next, sdrTmpl: comp ? detectSolderConn_(comp.art, comp.title) : null };
    }
  }
  if ("termId" in patch) { selectedTemplates = clearAutoTemplates(S, ep, ["prs", "ins"]); next = { ...next, termAuto: false }; }
  const after = { ...S, selectedTemplates, endpoints: S.endpoints.map((e) => (e.id === id ? next : e)) };
  // Выбрали разъём в «Сложной сборке» — к нему сразу его терминал из состава (владелец 13.10).
  if ("connId" in patch && !("termId" in patch) && S.tab === "complex") {
    const auto = { ...after, endpoints: after.endpoints.map((e) => (e.id === id && e.termAuto !== false ? { ...e, termAuto: true } : e)) };
    return autoPickTerminals(D, auto, undefined, id);
  }
  return after;
}

/** wireIdxs разъёма, на который не заведён ни один провод. */
export const NO_WIRES = -1;

export function toggleRoute(S: GenState, gen: Gen, id: string, wIdx: number): GenState {
  const ep = S.endpoints.find((e) => e.id === id);
  if (!ep) return S;
  const routed = new Set(gen.routedWireIdxs_(ep));
  if (routed.has(wIdx)) routed.delete(wIdx); else routed.add(wIdx);
  const allIdx = gen.activeWires_().map((w) => w.idx);
  const allOn = allIdx.length === routed.size && allIdx.every((i) => routed.has(i));
  // Пустой список значит «все провода»; разъём без проводов хранится как [NO_WIRES] — такого номера у провода нет.
  const list = allIdx.filter((i) => routed.has(i));
  return { ...S, endpoints: S.endpoints.map((e) => (e.id === id ? { ...e, wireIdxs: allOn ? [] : list.length ? list : [NO_WIRES] } : e)) };
}

/** Смена кабеля в строке: число жил снова из наименования (onWireChange). */
export function updateWire(S: GenState, idx: number, patch: Partial<WireEntry>): GenState {
  return { ...S, wires: S.wires.map((w) => {
    if (w.idx !== idx) return w;
    const next = { ...w, ...patch };
    if (patch.compId !== undefined && patch.compId !== w.compId) delete next.cores;
    return next;
  }) };
}

/** «Жил» в строке «Кабели» (владелец 14.10: Helukabel 15201 без записи в БД.ПРОВ генератор резал как 19 отдельных проводов).
 *  Технолог задаёт число жил сам; было 1 жила на штуку, а кол-во делится нацело — штуки пересчитываются в кабели,
 *  общее число жил не меняется (19 шт × 1 → 1 шт × 19). `per` — жил в кабеле до правки (wireCores_). */
export function setWireCores(S: GenState, idx: number, cores: number, per: number): GenState {
  const w = S.wires.find((x) => x.idx === idx);
  if (!w) return S;
  const n = Math.max(1, Math.round(cores) || 1), qty = Math.max(1, Math.round(Number(w.qty) || 1));
  const regroup = per <= 1 && n > 1 && qty % n === 0;
  return updateWire(S, idx, { cores: n, ...(regroup ? { qty: qty / n } : {}) });
}

/** Другой кабель в строке «Кабели» (713К.4, 10.12: провод ×4 сменили на 4-жильный кабель — осталось «Кол-во 4», вышло
 *  16 жил молча). Число жил меняется — кол-во пересчитывается так, чтобы жил хватило на прежние: 4 провода → 1 кабель
 *  на 4 жилы, 6 проводов → 2 кабеля; кабель на 4 жилы → 4 провода. Цвета жил прежнего кабеля к новому не относятся —
 *  снимаются (новый берёт свои из справочника); контакты остаются. Число жил то же — только смена позиции, как раньше. */
export function changeWireComp(D: GenData, S: GenState, idx: number, compId: string): GenState {
  const w = S.wires.find((x) => x.idx === idx);
  if (!w || w.compId === compId) return S;
  const before = makeGen(D, S).wireCores_(w);
  const moved = updateWire(S, idx, { compId });
  const next = moved.wires.find((x) => x.idx === idx)!;
  const after = makeGen(D, moved).wireCores_(next);
  if (after === before) return moved;
  const units = Math.max(1, Math.round(Number(w.qty) || 1)) * Math.max(1, before);
  const { coreColors: _colors, shieldTo: _shield, ...plain } = next;
  return { ...moved, wires: moved.wires.map((x) => (x.idx === idx ? { ...plain, qty: Math.max(1, Math.ceil(units / Math.max(1, after))) } : x)) };
}

/** Строку «Термоусадки на жгут» правит владелец: с этого момента она его — считается, даже если трубка занята ещё где-то. */
export function setHsRow(S: GenState, index: number, patch: Partial<Omit<HsRow, "auto">>): GenState {
  return { ...S, hs: { ...S.hs, rows: S.hs.rows.map((row, i) => (i === index ? { ...row, ...patch, auto: false } : row)) } };
}
/** «Добавить трубку»: своя строка владельца, длину и количество он вводит сам. */
export function addHsRow(S: GenState, compId: string): GenState {
  if (!compId) return S;
  return { ...S, hs: { ...S.hs, enabled: true, rows: [...S.hs.rows, { compId, len: "", cnt: "1", auto: false }] } };
}
/** «×» у строки: трубка уходит с жгута. */
export function removeHsRow(S: GenState, index: number): GenState {
  return { ...S, hs: { ...S.hs, rows: S.hs.rows.filter((_, i) => i !== index) } };
}

/** Оплётка включена/сменена — термоусадка на жгут следует за ней, пока галочку не трогали руками (syncHsWithBraid_). */
export function syncHsWithBraid_(D: GenData, S: GenState): GenState {
  if (S.hs.manual) return S;
  const g = makeGen(D, S);
  return { ...S, hs: { ...S.hs, enabled: g.hsDefaultOn_(g.harnessSleeveComps_(), g.rjEndsInBom_()) } };
}

// ── Справочники ERP → форма D (TcGenerator.gs read*ForGenerator_) ─────────────
const pick = (fields: Record<string, string>, ...keys: string[]) => {
  for (const key of keys) {
    const direct = fields[key];
    if (direct != null && String(direct).trim()) return String(direct).trim();
    const found = Object.keys(fields).find((name) => name.trim().toLowerCase() === key.toLowerCase());
    if (found && String(fields[found] || "").trim()) return String(fields[found]).trim();
  }
  return "";
};
export function terFromFields(id: string, f: Record<string, string>): TerRec {
  return { id, fields: f, article: f.terArticle || "", step: f.terStep || "", strip: f.terStrip || "", lPlus: f.terLPlus || "", lMinus: f.terLMinus || "",
    applicator: f.terApplicator || "", awgFrom: f.awgFrom || "", awgTo: f.awgTo || "", mm2From: f.mm2From || "", mm2To: f.mm2To || "",
    // A row stored before terArticleBag existed still has the sheet column «Артикул контакта (BAG)».
    articleBag: f.terArticleBag || String(Object.entries(f).find(([name]) => /\(bag\)/i.test(name))?.[1] || "").trim() };
}
export function coaxFromFields(f: Record<string, string>): CoaxRec {
  const explicit = Number(pick(f, "channels", "Количество каналов", "Число каналов", "Количество контактов"));
  const text = [pick(f, "Наименование"), pick(f, "Примечание"), pick(f, "coaxType", "Тип/Серия", "type")].join(" ");
  const stated = /(?:^|\s)(\d+)\s*(?:канал(?:а|ов)?|контакт(?:а|ов)?|[- ]?pin)(?![а-яёa-z])/i.exec(text);
  const candidate = Number.isSafeInteger(explicit) && explicit > 0 ? explicit : Number(stated?.[1]);
  const channels = Number.isSafeInteger(candidate) && candidate > 0 ? candidate : undefined;
  return {
    article: pick(f, "coaxArticle", "Артикул"), type: pick(f, "coaxType", "Тип/Серия", "type"), wire: pick(f, "coaxWire", "Провод", "wire"),
    mfr: pick(f, "coaxMfr", "Производитель", "mfr"), program: pick(f, "program", "Программа"),
    l1: pick(f, "l1", "L1"), l2: pick(f, "l2", "L2"), l3: pick(f, "l3", "L3"),
    lPlus: pick(f, "lPlus", "L+"), lMinus: pick(f, "lMinus", "L-", "L−"), pinType: pick(f, "pinType", "Тип пина"),
    shieldType: pick(f, "shieldType", "Тип экрана"), connArticle: pick(f, "connArticle", "Артикул разъёма", "Артикул разъема"),
    centerContact: pick(f, "Центральный контакт"),
    ...(channels ? { channels } : {}),
  };
}
/** Поля записи БД.КОАКС, которые создаёт «Добавить в БД.КОАКС» (addCoaxRecordToDb). */
export function coaxRecordFields(p: Omit<CoaxRec, "article">): Record<string, string> {
  const fields: Record<string, string> = {
    coaxArticle: p.connArticle, coaxType: p.type, coaxWire: p.wire, coaxMfr: p.mfr, program: p.program,
    l1: p.l1, l2: p.l2, l3: p.l3, lPlus: p.lPlus, lMinus: p.lMinus,
    pinType: p.pinType, shieldType: p.shieldType, connArticle: p.connArticle,
    ...(p.channels ? { channels: String(p.channels) } : {}),
  };
  return Object.fromEntries(Object.entries(fields).filter(([, v]) => String(v || "").trim()));
}
export function opFromFields(f: Record<string, string>): OpRec {
  return { opNumber: f.opNumber || "", opName: f.opName || "", tOp: f.tOp || "", tPrep: f.tPrep || "", tMachine: f.tMachine || "", ...(f["Машина"] ? { machine: f["Машина"] } : {}) };
}
/** parseWireDia_ над строками «Ø изоляции по маркам» (ключи полей = шапка по порядку: AWG · ГОСТ · Ø жилы · марки).
 *  Строки — GET /api/references/wire-dia (база монтажных проводов, 12 серий), раньше — СПР.КАБ · AWG. Размер только
 *  по ГОСТ (0,07 мм², AWG пусто) ищется по сечению. */
export function wireDiaFromRecords(rows: Array<Record<string, string>>): WireDia {
  if (!rows.length) return null;
  const headers = Object.keys(rows[0]);
  const awgCol = headers.findIndex((h) => h.trim().toLowerCase() === "awg");
  if (awgCol < 0) return null;
  const gostCol = headers.findIndex((h) => h.trim().toLowerCase() === "гост");
  const coreKey = headers[awgCol + 2];
  const marks = headers.map((h, c) => ({ name: h, norm: h.toLowerCase().replace(/[\s-]/g, ""), col: c })).filter((m) => m.col > awgCol + 2 && m.name);
  const byAwg: Record<string, WireDiaRow> = {}, byGost: Record<string, WireDiaRow> = {}, gostAwg: Record<string, number> = {};
  rows.forEach((r) => {
    const awg = String(r[headers[awgCol]] || "").trim();
    const gv = gostCol >= 0 ? parseFloat(String(r[headers[gostCol]] || "").replace(",", ".")) : NaN;
    if (!awg && !isFinite(gv)) return;
    const row: WireDiaRow = {};
    const core = parseFloat(String(r[coreKey] || "").replace(",", "."));
    if (isFinite(core) && core > 0) row.__core = core;
    marks.forEach((m) => { const v = parseFloat(String(r[m.name] || "").replace(",", ".")); if (isFinite(v) && v > 0) row[m.norm] = v; });
    String(r[WIRE_DIA_OLD_COLUMN_] || "").split(",").map((s) => s.trim().toLowerCase().replace(/[\s-]/g, "")).filter(Boolean)
      .forEach((norm) => { if (row[norm]) row[OLD_FLAG_ + norm] = 1; });
    if (awg) byAwg[awg] = row;
    if (isFinite(gv)) byGost[String(gv)] = row;
    if (isFinite(gv) && /^\d+$/.test(awg)) gostAwg[String(gv)] = Number(awg);
  });
  return { marks: marks.map((m) => ({ name: m.name, norm: m.norm })), byAwg, byGost, gostAwg };
}
/** parseCoaxDia_ над записями СПР.КАБ · коаксиал («Кабель | D1 | D2 | D3»). */
export function coaxDiaFromRecords(rows: Array<Record<string, string>>): CoaxCableDia {
  if (!rows.length) return null;
  const byCable: Record<string, { d1: string; d2: string; d3: string }> = {};
  rows.forEach((r) => {
    const cable = String(Object.values(r)[0] || "").trim();
    if (!cable) return;
    byCable[cable.toLowerCase().replace(/[\s-]/g, "")] = { d1: pick(r, "D1"), d2: pick(r, "D2"), d3: pick(r, "D3") };
  });
  return { byCable };
}

export { COAX_SHIELD_CLAMP, COAX_SHIELD_OPTIONS, coaxShieldKind_, opTypeName, type CoaxShieldKind };
