import { productionApi, type ProductionAbsence, type ProductionShift } from "./api";

/* «Календарь цеха» на экранах плана: праздники, отсутствия и смена (шкала дня). Одно правило для «Ресурсного
   планирования» и «Производственного плана»: обрыв не стирает уже загруженный календарь и не подменяет смену сменой по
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

/** Полоса «Календарь цеха не …» с «Повторить»; `without` — чего нельзя, пока календаря нет вовсе. */
export function CalendarNotice({ calendar, without, retry }: { calendar: ShopCalendar | null; without: string; retry: () => void }) {
  return <div className="error-banner load-error" role="alert">
    <span>{calendar ? "Календарь цеха не обновился — показан прежний" : `Календарь цеха не загружен — ${without}`}</span>
    <button type="button" className="secondary" onClick={retry}>Повторить</button>
  </div>;
}
