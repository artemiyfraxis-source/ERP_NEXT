import { expect, it } from "vitest";

/* Время на экране — одной функцией (10.12.2026, «Время на всех экранах»): момент (дата и время или время) показывается по
   часам смотрящего от верного момента, а наивная строка сервера читается как московская. Это умеет только `serverTime.ts`
   (`formatServerMoment` / `formatServerDateTime` / `formatServerClock`, `format.ts` — поверх него). Прямой
   `toLocale…String` с часами, `Intl.DateTimeFormat`, `getHours()` или `timeZone:` в другом файле читает строку сервера
   в поясе браузера — и один и тот же момент на двух экранах расходится на часы. */

const sources = import.meta.glob<string>("./**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true });

const FORBIDDEN: Array<[RegExp, string]> = [
  [/\.toLocaleTimeString\(/, "toLocaleTimeString"],
  [/\.toLocaleDateString\((?![^)]*\bweekday\b)/, "toLocaleDateString"],
  [/\.toLocaleString\([^)]*\b(?:hour|minute|day|month|year)\b/, "toLocaleString с датой или временем"],
  [/\bnew Intl\.DateTimeFormat\(/, "Intl.DateTimeFormat"],
  [/\.getHours\(\)/, "getHours()"],
  [/\.toTimeString\(/, "toTimeString"],
  [/\btimeZone:/, "timeZone:"],
];

/** Файлы, где такое вызывается намеренно. Новый файл сюда — только с причиной и только для календарной даты. */
const ALLOWED: Record<string, string> = {
  "./serverTime.ts": "единственный помощник времени",
  "./ErrorBoundary.tsx": "часы «сейчас» с секундами на экране ошибки — собственный момент браузера, не момент сервера",
  "./Gantt.tsx": "сетка Ганта считает минуты дня по местным полям Date, который уже получен через parseServerTime",
  "./harness/export/sheet-html.ts": "печатный лист (бумага): своя дата печати",
  "./FulfillmentPage.tsx": "ждёт PR 1372 (владелец файла): stamp() читает наивную строку в поясе браузера",
  "./WarehouseLotWindow.tsx": "ждёт PR 1373 (владелец файла): журнал движений партии",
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
