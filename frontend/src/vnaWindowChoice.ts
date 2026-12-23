import { setUrlParam, urlParam } from "./navigation";

/* Какое окно стенда ВАЦ открыть (владелец, 23.12.2026): новое или — временно, до его проверки на приборе — старое. Выбор помнит браузер;
   `?vna=classic` и `?vna=new` в адресе важнее и тоже запоминаются. Удалить вместе с папкой `vnaClassic`. */
export type VnaWindow = "new" | "classic";
const KEY = "erp-vna-window";

export function keepVnaWindow(choice: VnaWindow) {
  try { if (choice === "classic") window.localStorage.setItem(KEY, choice); else window.localStorage.removeItem(KEY); } catch { /* память браузера закрыта — выбор держит адрес */ }
  setUrlParam("vna", choice, "new");
}
export function chosenVnaWindow(): VnaWindow {
  const asked = urlParam("vna");
  if (asked === "classic" || asked === "new") { keepVnaWindow(asked); return asked; }
  try { return window.localStorage.getItem(KEY) === "classic" ? "classic" : "new"; } catch { return "new"; }
}
