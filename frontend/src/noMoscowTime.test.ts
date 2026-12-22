import { expect, it } from "vitest";

/* Часы цеха — Берлин (владелец 22.12.2026: «то что москва зашита это ошибка, зачем нам москва»). Пояс цеха живёт в одном
   месте — serverTime.ts (SHOP_ZONE из /api/clock, по умолчанию Europe/Berlin). Московский пояс, жёсткое смещение +03:00 и
   подписи времени «МСК» / «по Москве» / «московское время» в коде экранов и в тестах означают, что время снова зашито
   мимо часов цеха. Москва как город (адрес, площадка ЦАР, «Московский проспект», «Московский кабельный завод») — не
   пояс, охрана её не трогает. Исключение — наборы данных `__fixtures__` / `fixtures` (снимки ответов сервера как есть). */

const sources = import.meta.glob<string>("./**/*.{ts,tsx,css}", { query: "?raw", import: "default", eager: true });

const FORBIDDEN: Array<[RegExp, string]> = [
  [/Europe\/Moscow/, "Europe/Moscow"],
  [/\+03:?00\b/, "+03:00"],
  [/МСК/, "МСК"],
  [/по Москве/i, "«по Москве»"],
  [/московск(?:ое|ому|ого|им)\s+врем/i, "«московское время»"],
];

/** Что в строке выдаёт московское время. */
function moscowTimeIn(line: string): string[] {
  return FORBIDDEN.filter(([pattern]) => pattern.test(line)).map(([, name]) => name);
}

const SELF = "./noMoscowTime.test.ts";

it("во frontend нет московского пояса, +03:00 и «МСК» — только часы цеха из serverTime.ts", () => {
  const found: string[] = [];
  for (const [file, text] of Object.entries(sources)) {
    if (file === SELF || /\/(__fixtures__|fixtures)\//.test(file)) continue;
    text.split("\n").forEach((line, index) => {
      for (const name of moscowTimeIn(line)) found.push(`${file}:${index + 1} ${name}`);
    });
  }
  expect(found, "пояс цеха — serverTime.SHOP_ZONE; время на экране — formatServer* / shopToday()").toEqual([]);
});

it("охрана ловит время, а не город: адреса и названия с «Москва» / «Московский» проходят", () => {
  for (const ok of [
    "г. Москва, ул. 6-я Радиальная, д. 17",
    "Санкт-Петербург, Московский проспект, д. 1",
    "ООО «Московский кабельный завод»",
    "Московская обл., г. Раменское",
    "СДЭК · Москва, пункт выдачи",
  ]) expect(moscowTimeIn(ok), ok).toEqual([]);
  for (const bad of [
    "08:00 МСК", "срок по Москве", "московское время сервера", "по московскому времени",
    'timeZone: "Europe/Moscow"', '"2026-12-08T09:00:00+03:00"', "+0300",
  ]) expect(moscowTimeIn(bad), bad).not.toEqual([]);
});
