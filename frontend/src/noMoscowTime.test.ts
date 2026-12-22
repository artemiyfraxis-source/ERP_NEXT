import { expect, it } from "vitest";

/* Часы цеха — Берлин (владелец 22.12.2026: «то что москва зашита это ошибка, зачем нам москва»). Пояс цеха живёт в одном
   месте — serverTime.ts (SHOP_ZONE из /api/clock, по умолчанию Europe/Berlin). Московский пояс, жёсткое смещение +03:00 и
   подпись «МСК» в коде экранов и в тестах означают, что время снова зашито мимо часов цеха. Слово «Москва» как город
   (адрес, площадка ЦАР) — не пояс, его охрана не трогает. Исключение — только наборы данных `__fixtures__` / `fixtures`
   (снимки ответов сервера как есть). */

const sources = import.meta.glob<string>("./**/*.{ts,tsx,css}", { query: "?raw", import: "default", eager: true });

const FORBIDDEN: Array<[RegExp, string]> = [
  [/Europe\/Moscow/, "Europe/Moscow"],
  [/\+03:?00\b/, "+03:00"],
  [/МСК/, "МСК"],
  [/\bMSK\b/, "MSK"],
  [/по Москве|московск/i, "московское время"],
];

const SELF = "./noMoscowTime.test.ts";

it("во frontend нет московского пояса, +03:00 и «МСК» — только часы цеха из serverTime.ts", () => {
  const found: string[] = [];
  for (const [file, text] of Object.entries(sources)) {
    if (file === SELF || /\/(__fixtures__|fixtures)\//.test(file)) continue;
    text.split("\n").forEach((line, index) => {
      for (const [pattern, name] of FORBIDDEN) if (pattern.test(line)) found.push(`${file}:${index + 1} ${name}`);
    });
  }
  expect(found, "пояс цеха — serverTime.SHOP_ZONE; время на экране — formatServer* / shopToday()").toEqual([]);
});
