import { vi } from "vitest";

/** Автоперечитывание «Моих заданий» (раз в минуту и при возврате на вкладку) по команде теста: перехватывает минутный
 *  таймер страницы, делает вкладку видимой. Возвращает функцию «тик таймера + visibilitychange». Сбрасывается
 *  `vi.restoreAllMocks()`. */
export function captureQueueRefresh(): () => void {
  const ticks: Array<() => void> = [];
  const original = window.setInterval.bind(window);
  vi.spyOn(window, "setInterval").mockImplementation(((handler: TimerHandler, timeout?: number, ...args: unknown[]) => {
    if (timeout === 60_000 && typeof handler === "function") {
      ticks.push(handler as () => void);
      return 0;
    }
    return original(handler, timeout, ...args);
  }) as typeof window.setInterval);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  return () => {
    ticks.at(-1)?.();
    document.dispatchEvent(new Event("visibilitychange"));
  };
}
