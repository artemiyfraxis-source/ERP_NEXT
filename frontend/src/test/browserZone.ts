/** Браузер в другом поясе для проверки «часов цеха» внутри одного прогона: пояс процесса тестов задаёт vite.config
 *  (по умолчанию пояс цеха, ERP_TEST_TZ — любой другой), а сменить пояс воркера на лету Node не даёт. Подмена Date
 *  читает строку без пояса («2026-12-08T09:00:00») как браузер с поясом UTC+offset — ровно тот разбор, на котором
 *  ломается код, не знающий о времени сервера. */
const NAIVE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

/** Только синхронный run: подмена Date снимается в finally до первого await асинхронного кода. */
export function inBrowserZone<T>(offsetHours: number, run: () => T & (T extends PromiseLike<unknown> ? never : unknown)): T {
  const Real = Date;
  class Zoned extends Real {
    constructor(...args: unknown[]) {
      const [value] = args;
      if (args.length === 1 && typeof value === "string" && NAIVE.test(value)) super(Real.parse(`${value}Z`) - offsetHours * 3_600_000);
      else super(...(args as []));
    }
  }
  globalThis.Date = Zoned as DateConstructor;
  try {
    const result = run();
    if (result && typeof (result as { then?: unknown }).then === "function") throw new Error("inBrowserZone: run должен быть синхронным");
    return result;
  } finally {
    globalThis.Date = Real;
  }
}

/** Браузеры в чужих поясах (зимой): Нью-Йорк, Берлин, Екатеринбург. */
export const NEW_YORK = -5;
export const BERLIN = 1;
export const YEKATERINBURG = 5;
