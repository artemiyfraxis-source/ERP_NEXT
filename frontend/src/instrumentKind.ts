import type { ProductionInstrument } from "./api";

/* Вид средства измерений для экранов ОТК: какой прибор уместен в окне замера КСВН и в строке «Чем» чек-листа.
   Сервер вида в списке СИ не отдаёт отдельным полем — признаки те, что есть: «Программа ВАЦ» (`vna_app`), тип СИ
   «ВАЦ» и слова названия. Замер КСВН — только векторным анализатором цепей (штангенциркуль в паспорте не измеряет КСВН). */

type Marked = Pick<ProductionInstrument, "name"> & Partial<Pick<ProductionInstrument, "instrument_type" | "vna_app">>;

const WORD = "(?<![\\p{L}\\p{N}])";
const END = "(?![\\p{L}\\p{N}])";
const ANALYSER = new RegExp(`анализатор\\p{L}*\\s+цеп|${WORD}вац${END}|${WORD}vna${END}`, "iu");
const DIMENSIONS = /штангенциркул|ШЦ|микрометр|линейк|рулетк|угломер|нутромер|глубиномер|щуп|шаблон|калибр|штангенглубиномер/iu;
const ELECTRICAL = /мультиметр|тестер|мегаомметр|омметр|мико|прозвон|изоляци|пробойн|ампервольт/iu;

/** Это векторный анализатор цепей (ВАЦ): задана программа ВАЦ, тип СИ «ВАЦ» или так сказано в названии. */
export function isVectorAnalyser(item: Marked): boolean {
  if (item.vna_app) return true;
  return ANALYSER.test(`${item.instrument_type ?? ""} ${item.name}`);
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
