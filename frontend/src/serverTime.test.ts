import { describe, expect, it } from "vitest";
import {
  formatServerClock, formatServerDateTime, formatServerMoment, localInputMoment, nextLocalWorkingDay, parseServerTime, serverDay, toLocalInput,
  toServerWall, viewerDay,
} from "./serverTime";

const at = (value: string) => parseServerTime(value)?.getTime();

describe("parseServerTime", () => {
  const moment = Date.parse("2026-12-08T09:00:00Z");
  it("наивная строка — московское время", () => {
    expect(at("2026-12-08T12:00:00")).toBe(moment);
    expect(at("2026-12-08 12:00:00")).toBe(moment);
    expect(at("2026-12-08T12:00")).toBe(moment);
  });
  it("микросекунды Python", () => {
    expect(at("2026-12-08T12:00:00.123456")).toBe(moment + 123);
    expect(at("2026-12-08 12:00:00.5")).toBe(moment + 500);
    expect(at("2026-12-08T09:00:00.123456Z")).toBe(moment + 123);
  });
  it("Z и смещение — как есть, пробел вместо T тоже", () => {
    expect(at("2026-12-08T09:00:00Z")).toBe(moment);
    expect(at("2026-12-08T12:00:00+03:00")).toBe(moment);
    expect(at("2026-12-08 12:00:00+03:00")).toBe(moment);
    expect(at("2026-12-08T10:00:00+01:00")).toBe(moment);
    expect(at("2026-12-08T10:00:00+0100")).toBe(moment);
  });
  it("смещение без минут", () => {
    expect(at("2026-12-08T12:00:00+03")).toBe(moment);
    expect(at("2026-12-08 04:00:00-05")).toBe(moment);
  });
  it("только дата — календарный день по местным часам", () => {
    const date = parseServerTime("2026-12-08")!;
    expect([date.getFullYear(), date.getMonth(), date.getDate()]).toEqual([2026, 11, 8]);
    expect(parseServerTime("2026-02-30")).toBeNull();
  });
  it("мусор — null", () => {
    for (const bad of ["", "   ", "вчера", "2026-13-01T10:00:00", "2026-12-08T25:00:00", "12:00", null, undefined]) {
      expect(parseServerTime(bad)).toBeNull();
    }
  });
});

describe("machine card and setup times (09.12.2026: one clock on one screen)", () => {
  it("formats a naive server time and an aware one alike, by the viewer's clock", () => {
    expect(formatServerMoment("2026-12-09T15:05:00")).toBe("09.12 15:05");
    expect(formatServerMoment("2026-12-09T12:05:00Z")).toBe("09.12 15:05");
    expect(formatServerClock("2026-12-09T15:05:00+03:00")).toBe("15:05");
    expect(formatServerClock("вчера")).toBe("");
  });

  it("sends a typed datetime-local with the viewer's zone and skips weekends for the default day", () => {
    expect(localInputMoment("2026-12-10T08:00")).toBe("2026-12-10T08:00:00+03:00");
    expect(localInputMoment("2026-12-10")).toBe("");
    expect(nextLocalWorkingDay(new Date(2026, 11, 11, 23, 30))).toBe("2026-12-14");
  });
});

/* Один момент — одни часы на всех экранах (10.12.2026, «Время на всех экранах»): считаем от верного момента,
   поясом смотрящего. Пояс тестов закреплён за Москвой (vite.config), поэтому смотрящего подставляем аргументом. */
const BERLIN = "Europe/Berlin", YEKATERINBURG = "Asia/Yekaterinburg";

describe("один момент по часам смотрящего", () => {
  const NAIVE = "2026-12-10T16:32:00"; // наивная строка сервера — Москва, UTC+3: 13:32 UTC
  it("Берлин (UTC+1) и Екатеринбург (UTC+5) видят свои часы того же момента", () => {
    expect(formatServerMoment(NAIVE, BERLIN)).toBe("10.12 14:32");
    expect(formatServerMoment(NAIVE, YEKATERINBURG)).toBe("10.12 18:32");
    expect(formatServerClock(NAIVE, BERLIN)).toBe("14:32");
    expect(formatServerDateTime(NAIVE, YEKATERINBURG)).toBe("10.12.2026 18:32");
    expect(formatServerDateTime(NAIVE, "Europe/Moscow")).toBe("10.12.2026 16:32");
  });
  it("строка с поясом, Z и число — тот же момент, что наивная московская", () => {
    for (const same of ["2026-12-10T13:32:00Z", "2026-12-10T16:32:00+03:00", "2026-12-10T14:32:00+01:00", "2026-12-10 13:32:00.123456+00:00"]) {
      expect(formatServerMoment(same, BERLIN)).toBe("10.12 14:32");
    }
    expect(formatServerMoment(Date.parse("2026-12-10T13:32:00Z"), BERLIN)).toBe("10.12 14:32");
    expect(formatServerMoment(new Date("2026-12-10T13:32:00Z"), YEKATERINBURG)).toBe("10.12 18:32");
  });
  it("момент около полуночи меняет и день: 23:30 Берлина — уже 01:30 Москвы", () => {
    expect(formatServerMoment("2026-12-10T22:30:00Z", BERLIN)).toBe("10.12 23:30");
    expect(formatServerMoment("2026-12-10T22:30:00Z", "Europe/Moscow")).toBe("11.12 01:30");
    expect(viewerDay("2026-12-10T22:30:00Z", BERLIN)).toBe("2026-12-10");
    expect(serverDay("2026-12-10T22:30:00Z")).toBe("2026-12-11");
  });
  it("календарная дата не сдвигается ни в каком поясе", () => {
    for (const zone of [BERLIN, YEKATERINBURG, "America/Los_Angeles", "Pacific/Kiritimati"]) {
      expect(viewerDay("2026-12-11", zone)).toBe("2026-12-11");
      expect(formatServerMoment("2026-12-11", zone)).toBe("11.12");
      expect(formatServerDateTime("2026-12-11", zone)).toBe("11.12.2026");
      expect(formatServerClock("2026-12-11", zone)).toBe("");
    }
    expect(serverDay("2026-12-11")).toBe("2026-12-11");
  });
  it("нераспознанное — как есть или пусто, никогда Invalid Date", () => {
    expect(formatServerMoment("вчера", BERLIN)).toBe("вчера");
    expect(formatServerMoment(null)).toBe("");
    expect(formatServerClock("вчера", BERLIN)).toBe("");
    expect(viewerDay("вчера")).toBe("");
    expect(toLocalInput("вчера")).toBe("");
  });
  it("поле datetime-local: показ и отправка обратны друг другу (08:00 → момент → 08:00)", () => {
    for (const typed of ["2026-12-10T08:00", "2026-12-10T23:45", "2026-07-01T00:15"]) {
      expect(toLocalInput(localInputMoment(typed))).toBe(typed);
    }
    // Московское время сервера в поле Берлина: 08:00 МСК — 06:00 у смотрящего.
    expect(toLocalInput("2026-12-10T08:00:00", BERLIN)).toBe("2026-12-10T06:00");
    expect(toLocalInput("2026-12-10T08:00:00", YEKATERINBURG)).toBe("2026-12-10T10:00");
  });
  it("«Плановый старт»: Берлин печатает 08:00 — серверу уходит наивное 10:00 цеха, а не «+01:00»", () => {
    // Часы смотрящего в тесте — Москва, поэтому ввод Берлина задан моментом: 08:00+01:00 = 07:00Z.
    expect(toServerWall(new Date(Date.parse("2026-12-10T08:00:00+01:00")))).toBe("2026-12-10T10:00");
    expect(toServerWall(new Date(Date.parse("2026-12-10T08:00:00+05:00")))).toBe("2026-12-10T06:00");
  });
  it("наивное время для сервера считается от момента, а не от часов смотрящего", () => {
    expect(toServerWall(Date.parse("2026-12-10T05:00:00Z"))).toBe("2026-12-10T08:00");
    expect(toServerWall("2026-12-10T08:00:00+01:00")).toBe("2026-12-10T10:00");
  });
});

describe("переход Берлина на летнее и зимнее время", () => {
  // Берлин: последнее воскресенье марта (29.03.2026, 02:00 → 03:00) и октября (25.10.2026, 03:00 → 02:00). Москва — всегда +3.
  it("один и тот же московский час — на 2 часа раньше летом и на 1 час раньше зимой", () => {
    expect(formatServerMoment("2026-03-28T12:00:00", BERLIN)).toBe("28.03 10:00");
    expect(formatServerMoment("2026-03-29T12:00:00", BERLIN)).toBe("29.03 11:00");
    expect(formatServerMoment("2026-10-24T12:00:00", BERLIN)).toBe("24.10 11:00");
    expect(formatServerMoment("2026-10-25T12:00:00", BERLIN)).toBe("25.10 10:00");
  });
  it("ночь перехода: 03:30 МСК 29.03 — это 01:30 Берлина, 04:30 МСК — уже 03:30 (часа 02:xx нет)", () => {
    expect(formatServerClock("2026-03-29T03:30:00", BERLIN)).toBe("01:30");
    expect(formatServerClock("2026-03-29T04:30:00", BERLIN)).toBe("03:30");
    expect(formatServerClock("2026-10-25T04:30:00", BERLIN)).toBe("02:30");
    expect(formatServerClock("2026-10-25T05:30:00", BERLIN)).toBe("03:30");
  });
  it("поле datetime-local: показ, момент и наивное московское время согласованы в дни перехода", () => {
    expect(toLocalInput("2026-03-29T12:00:00", BERLIN)).toBe("2026-03-29T11:00");
    expect(toLocalInput("2026-10-25T12:00:00", BERLIN)).toBe("2026-10-25T10:00");
    expect(toServerWall(Date.parse("2026-03-29T09:00:00Z"))).toBe("2026-03-29T12:00");
    expect(toServerWall(Date.parse("2026-10-25T09:00:00Z"))).toBe("2026-10-25T12:00");
  });
  it("кругом: введённое смотрящим → наивное московское → показ смотрящему даёт то же самое", () => {
    for (const typed of ["2026-03-28T23:30", "2026-03-29T08:00", "2026-03-29T15:45", "2026-10-24T23:30", "2026-10-25T08:00", "2026-10-25T15:45"]) {
      expect(toLocalInput(localInputMoment(typed))).toBe(typed);
      expect(toLocalInput(toServerWall(new Date(typed)))).not.toBe("");
    }
  });
});
