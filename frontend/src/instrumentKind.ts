import type { ProductionInstrument } from "./api";

/* Вид средства измерений для экранов ОТК: какой прибор уместен в окне замера КСВН и в строке «Чем» чек-листа.
   Сервер вида в списке СИ не отдаёт отдельным полем — признаки те, что есть: «Программа ВАЦ» (`vna_app`), тип СИ
   «ВАЦ» и слова названия. Замер КСВН — только векторным анализатором цепей (штангенциркуль в паспорте не измеряет КСВН). */

type Marked = Pick<ProductionInstrument, "name"> & Partial<Pick<ProductionInstrument, "instrument_type" | "vna_app">> & {
  /** Серверный признак ВАЦ (PR #1289, `card.instruments`): если он есть в ответе — решает он. */
  is_vna?: boolean | null;
};

const WORD = "(?<![\\p{L}\\p{N}])";
const END = "(?![\\p{L}\\p{N}])";
const ANALYSER = new RegExp(`анализатор\\p{L}*\\s+цеп|${WORD}вац${END}|${WORD}vna${END}`, "iu");
const DIMENSIONS = /штангенциркул|ШЦ|микрометр|линейк|рулетк|угломер|нутромер|глубиномер|щуп|шаблон|калибр|штангенглубиномер/iu;
const ELECTRICAL = /мультиметр|тестер|мегаомметр|омметр|мико|прозвон|изоляци|пробойн|ампервольт/iu;

// Принадлежности ВАЦ с «ВАЦ» в названии — это не анализатор: набор мер, калибровочный комплект, кабель, переход, нагрузка.
const NOT_ANALYSER = /набор|(?<![\p{L}\p{N}])мер(?:ы|а|ах)?(?![\p{L}\p{N}])|комплект|кабел|калибров|переход|нагрузк/iu;

/** Это векторный анализатор цепей (ВАЦ). Порядок признаков: серверный `is_vna` → «Программа ВАЦ» / тип СИ «ВАЦ» →
 *  название только как последний запас и без принадлежностей («Набор мер для ВАЦ» — не анализатор). */
export function isVectorAnalyser(item: Marked): boolean {
  if (typeof item.is_vna === "boolean") return item.is_vna;
  if (item.vna_app) return true;
  const type = (item.instrument_type ?? "").trim();
  if (/^ВАЦ$/iu.test(type) || /анализатор\p{L}*\s+цеп/iu.test(type)) return true;
  return !NOT_ANALYSER.test(item.name) && ANALYSER.test(item.name);
}

export type CheckKind = "visual" | "dimensions" | "marking" | "vswr" | "continuity" | "insulation" | "passport";

/** Подходит ли прибор к виду проверки: КСВН — только ВАЦ; размеры — штангенциркуль, линейка и подобные; прозвонка и
 *  изоляция — электрические приборы. ВАЦ в проверки, кроме КСВН, не годится никогда. */
export function suitsCheck(kind: CheckKind, item: Marked): boolean {
  if (kind === "vswr") return isVectorAnalyser(item);
  if (isVectorAnalyser(item)) return false;
  const text = `${item.instrument_type ?? ""} ${item.name}`;
  if (kind === "dimensions") return DIMENSIONS.test(text);
  if (kind === "continuity" || kind === "insulation") return ELECTRICAL.test(text);
  return true;
}

type Dated = Pick<ProductionInstrument, "status"> & Partial<Pick<ProductionInstrument, "validity" | "display_status">>;

/** Поверка просрочена: сервер сказал `validity` / `display_status`; в ответе без этих полей — только хранимый статус. */
export const isExpired = (item: Dated): boolean => item.validity === "expired" || item.display_status === "Просрочена";

/** Прибор можно выбрать для замера: действует и не просрочен («До 30 дней» — ещё действует). */
export const isUsable = (item: Dated): boolean =>
  !isExpired(item) && (item.display_status === "До 30 дней" || (item.display_status ?? item.status) === "Действует");
