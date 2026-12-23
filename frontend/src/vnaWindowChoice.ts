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
export function chosenVnaWindow(): VnaWindow {
  const asked = urlParam("vna");
  if (asked === "classic" || asked === "new") return asked;
  try { return window.localStorage.getItem(KEY) === "classic" ? "classic" : "new"; } catch { return "new"; }
}
