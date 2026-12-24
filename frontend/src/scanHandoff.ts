import { useRef, type KeyboardEvent } from "react";
import { SCAN_PAUSE_MS } from "./PageWindow";

/* Скан, пришедший не в то поле: фокус и сам код уходят в поле набора окна (`data-kit-scan`). */

/** Фокус туда, где ждут скан: поле набора этого окна; в окне без него — само окно (Enter сканера ничего не нажмёт). */
export function focusScan(from: Element | null) {
  const win = from?.closest("[data-page-window]");
  const field = win?.querySelector<HTMLInputElement>("[data-kit-scan]");
  if (field) { field.focus({ preventScroll: true }); field.select(); return field; }
  const box = win?.querySelector<HTMLElement>('[role="dialog"]');
  if (box) box.focus({ preventScroll: true });
  else (from as HTMLElement | null)?.blur?.();
  return null;
}

/** Скан, набранный не в то поле, уходит в поле набора и обрабатывается как обычный. */
export function passScan(from: Element, code: string) {
  const field = focusScan(from);
  if (!field) return;
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, code);
  field.dispatchEvent(new Event("input", { bubbles: true }));
  window.setTimeout(() => field.form?.requestSubmit());  // после того как поле приняло значение
}

/** Меню «⋯» и скан (24.12.2026): Enter сканера нажимал пункт в фокусе — «Снять резерв», «Нет на складе». Знаки подряд и
    следом Enter или Tab — скан: меню закрывается, ничего не нажимается, код уходит в поле набора окна. Обработчики — на
    обёртку меню: нажатия кнопки «⋯» и пунктов (и в портале) проходят через неё. */
export function useMenuScanGuard(close: () => void, trigger: { current: HTMLElement | null }) {
  const typed = useRef({ text: "", last: 0 });
  return {
    onKeyDownCapture: (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const burst = typed.current;
      const now = Date.now();
      if (now - burst.last > SCAN_PAUSE_MS) burst.text = "";
      if (event.key === "Enter" || event.key === "Tab") {
        const code = burst.text.trim();
        burst.text = "";
        if (!code) return;  // без набора перед ней — нажатие человека
        event.preventDefault();
        event.stopPropagation();
        close();
        if (trigger.current) passScan(trigger.current, code);
      } else if (event.key.length === 1) {
        if (event.key === " " && !burst.text) return;  // пробел сам по себе нажимает пункт, как всегда
        if (event.key === " ") event.preventDefault();
        burst.text += event.key;
        burst.last = now;
      } else if (event.key !== "Shift" && event.key !== "CapsLock") burst.text = "";
    },
    onKeyUpCapture: (event: KeyboardEvent) => { if (event.key === " " && typed.current.text) event.preventDefault(); },
  };
}
