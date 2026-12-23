import { setUrlParam, urlParam } from "./navigation";

/* Какое окно стенда ВАЦ открыть (владелец, 23.12.2026): новое или — временно, до его проверки на приборе — старое. Браузер помнит только
   выбор кнопкой; `?vna=classic` и `?vna=new` в адресе важнее, но действуют на одно открытие: чужая ссылка не меняет окно насовсем.
   Удалить вместе с папкой `vnaClassic`. */
export type VnaWindow = "new" | "classic";
const KEY = "erp-vna-window";

/** Выбрали кнопкой: запомнить, адрес больше не указ. */
export function keepVnaWindow(choice: VnaWindow) {
  try { if (choice === "classic") window.localStorage.setItem(KEY, choice); else window.localStorage.removeItem(KEY); } catch { /* память браузера закрыта — выбор до перезагрузки */ }
  setUrlParam("vna", null);
}
/** Окно упало или его сменили: на кабелях то, что в нём сканировали последним, а страница знает только изделие из ссылки ОТК и последнее
 *  измеренное. Пока изделие не выбрали заново, ни одно из них не подставляется — и после любой перезагрузки, хоть второй подряд. Помнит вкладка. */
const RESCAN = "erp-vna-rescan";
export function askRescan() {
  try { window.sessionStorage.setItem(RESCAN, "1"); } catch { /* память вкладки закрыта */ }
  setUrlParam("otk_serial", null);
}
export const rescanAsked = (): boolean => { try { return window.sessionStorage.getItem(RESCAN) === "1"; } catch { return false; } };
export function dropRescan() { try { window.sessionStorage.removeItem(RESCAN); } catch { /* память вкладки закрыта */ } }

export function chosenVnaWindow(): VnaWindow {
  const asked = urlParam("vna");
  if (asked === "classic" || asked === "new") return asked;
  try { return window.localStorage.getItem(KEY) === "classic" ? "classic" : "new"; } catch { return "new"; }
}
