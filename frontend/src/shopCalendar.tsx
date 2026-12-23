import { productionApi, type ProductionAbsence, type ProductionShift } from "./api";

/* «Календарь цеха» на «Ресурсном планировании»: праздники, отсутствия и смена (шкала дня). Обрыв не стирает уже загруженный календарь и не подменяет смену сменой по
   умолчанию — по ней полосы, часы людей и старты были бы неверны. */

export interface ShopCalendar { holidays: string[]; absences: ProductionAbsence[]; shift: ProductionShift | null }

/** Пока календарь ни разу не пришёл: праздников и отсутствий не знаем. */
export const NO_CALENDAR: ShopCalendar = { holidays: [], absences: [], shift: null };

/** Календарь с сервера; не пришёл — null (прежний остаётся у экрана). */
export function readShopCalendar(): Promise<ShopCalendar | null> {
  return productionApi.calendar()
    .then((result) => ({ holidays: result.holidays ?? [], absences: result.absences ?? [], shift: result.shift ?? null }))
    .catch(() => null);
}

/** Повторный отказ: на экране прежний календарь — он не должен выглядеть свежим. */
export const CALENDAR_STALE = "Календарь цеха не обновился — показан прежний";
