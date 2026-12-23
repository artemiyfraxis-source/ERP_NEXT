import { expect, it } from "vitest";

/* Время на экране — одной функцией (10.12.2026, «Время на всех экранах»; Берлин с 22.12.2026): момент (дата и время или
   время) показывается по часам цеха от верного момента на любом ПК, а наивная строка сервера читается как время цеха.
   Это умеет только `serverTime.ts` (`formatServer*`, `serverDay`, `shopToday`, `addDays`, `weekdayOf`; `format.ts` —
   поверх него). Прямой `toLocale…String` с датой, `Intl.DateTimeFormat`, `getHours()`, `getDay()`, `setDate()` или
   `timeZone:` в другом файле читает момент в поясе браузера — и на ПК в другом поясе день и часы расходятся с цехом. */

const sources = import.meta.glob<string>("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true });

const FORBIDDEN: Array<[RegExp, string]> = [
  [/\.toLocaleTimeString\(/, "toLocaleTimeString"],
  [/\.toLocaleDateString\(/, "toLocaleDateString"],
  [/\.toLocaleString\([^)]*\b(?:hour|minute|day|month|year)\b/, "toLocaleString с датой или временем"],
  [/\.toLocaleString\(\s*$/, "toLocaleString с параметрами на следующих строках"],
  [/\.toLocaleString\(\)/, "toLocaleString без параметров"],
  [/new Date\([^)]*\)\.(?:getDate|getMonth|getFullYear|getMinutes)\(\)/, "поля Date, собранного из строки, в одной строке"],
  [/Date\.parse\([^)]*\)[^;]*\.(?:getDate|getHours|getMinutes)\(/, "Date.parse и getDate/getHours/getMinutes"],
  [/toISOString\(\)\.slice\(0, ?10\)/, "toISOString().slice(0, 10) как день"],
  [/\bnew Intl\.DateTimeFormat\(/, "Intl.DateTimeFormat"],
  [/\.getHours\(\)/, "getHours()"],
  [/\.getDay\(\)/, "getDay() — день недели в поясе браузера; weekdayOf / shortWeekday"],
  [/\.setDate\(/, "setDate() — сдвиг дня в поясе браузера; addDays"],
  [/\.getTimezoneOffset\(/, "getTimezoneOffset() — пояс браузера; пояс цеха — serverTime"],
  [/\.toTimeString\(/, "toTimeString"],
  [/\btimeZone:/, "timeZone:"],
];

/* Чего охрана НЕ ловит: `new Date(строка)` с полями Date в другой строке (`const d = new Date(x); … d.getDate()`),
   `toLocaleString` на значении, не заданном литералом параметров (`toLocaleString(locale, opts)` с переменной opts),
   и день, собранный руками из `getFullYear/getMonth/getDate` у `new Date()` («сегодня» браузера) — их ищет ревью:
   «сегодня» берите через `shopToday()`, день момента — через `serverDay`. Строка-комментарий пропускается целиком. */

/** Файлы, где такое вызывается намеренно. Новый файл сюда — только с причиной и только для календарной даты. */
const ALLOWED: Record<string, string> = {
  "./serverTime.ts": "единственный помощник времени",
};

it("момент сервера на экране показывает только serverTime.ts", () => {
  const found: string[] = [];
  for (const [file, text] of Object.entries(sources)) {
    if (/\.test\.tsx?$/.test(file) || file in ALLOWED) continue;
    text.split("\n").forEach((line, index) => {
      if (/^\s*(\/\/|\*|\/\*)/.test(line)) return;
      for (const [pattern, name] of FORBIDDEN) if (pattern.test(line)) found.push(`${file}:${index + 1} ${name}`);
    });
  }
  expect(found, "время — через formatServerMoment / formatServerDateTime / formatServerClock из serverTime.ts").toEqual([]);
});

it("в списке разрешённых нет файлов, которых уже нет", () => {
  for (const file of Object.keys(ALLOWED)) expect(file in sources, file).toBe(true);
});
