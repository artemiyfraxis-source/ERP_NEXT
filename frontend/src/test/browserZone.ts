/** Браузер в другом поясе для проверки «часов цеха»: процесс тестов закреплён за Москвой (vite.config, TZ), а сменить
 *  пояс воркера на лету Node не даёт. Подмена Date читает строку без пояса («2026-12-08T09:00:00») как браузер с
 *  поясом UTC+offset — ровно тот разбор, на котором ломается код, не знающий о времени сервера. */
const NAIVE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

export function inBrowserZone<T>(offsetHours: number, run: () => T): T {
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
    return run();
  } finally {
    globalThis.Date = Real;
  }
}

export const BERLIN = 1;
export const MOSCOW = 3;
