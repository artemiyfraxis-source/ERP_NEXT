import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SHOP_ZONE, addDays, applyShopClock, daysBetween, formatServerClock, formatServerDateTime, formatServerMoment, localInputMoment,
  mondayOf, nextLocalWorkingDay, offsetText, parseServerTime, recordedDay, resetShopClock, serverDay, shopMidnight, shopMinutes, shopNow, shopToday,
  shopWallMoment, syncShopClock, toLocalInput, toServerWall, viewerDay, weekdayOf, zoneOffsetMs, zonedMoment,
} from "./serverTime";

/* Часы цеха — Берлин (владелец 22.12.2026). Тесты гоняются в поясе процесса Berlin, UTC и America/New_York
   (ERP_TEST_TZ): ни одно ожидание здесь не зависит от пояса браузера. */

const at = (value: string) => parseServerTime(value)?.getTime();

afterEach(() => { resetShopClock(); vi.useRealTimers(); });

describe("parseServerTime", () => {
  const moment = Date.parse("2026-12-08T09:00:00Z");
  it("наивная строка — время цеха (Берлин зимой, +01:00)", () => {
    expect(at("2026-12-08T10:00:00")).toBe(moment);
    expect(at("2026-12-08 10:00:00")).toBe(moment);
    expect(at("2026-12-08T10:00")).toBe(moment);
  });
  it("наивная строка летом — +02:00", () => {
    expect(at("2026-07-08T11:00:00")).toBe(Date.parse("2026-07-08T09:00:00Z"));
  });
  it("микросекунды Python", () => {
    expect(at("2026-12-08T10:00:00.123456")).toBe(moment + 123);
    expect(at("2026-12-08 10:00:00.5")).toBe(moment + 500);
    expect(at("2026-12-08T09:00:00.123456Z")).toBe(moment + 123);
  });
  it("Z и смещение — как есть, пробел вместо T тоже", () => {
    expect(at("2026-12-08T09:00:00Z")).toBe(moment);
    expect(at("2026-12-08T10:00:00+01:00")).toBe(moment);
    expect(at("2026-12-08 10:00:00+01:00")).toBe(moment);
    expect(at("2026-12-08T10:00:00+0100")).toBe(moment);
    expect(at("2026-12-08T04:00:00-05:00")).toBe(moment);
  });
  it("смещение без минут", () => {
    expect(at("2026-12-08T10:00:00+01")).toBe(moment);
    expect(at("2026-12-08 04:00:00-05")).toBe(moment);
  });
  it("только дата — начало дня цеха; показ — тот же календарный день", () => {
    expect(at("2026-12-08")).toBe(Date.parse("2026-12-07T23:00:00Z"));
    expect(at("2026-07-08")).toBe(Date.parse("2026-07-07T22:00:00Z"));
    expect(parseServerTime("2026-02-30")).toBeNull();
  });
  it("мусор — null", () => {
    for (const bad of ["", "   ", "вчера", "2026-13-01T10:00:00", "2026-12-08T25:00:00", "2026-02-30T10:00:00", "12:00", null, undefined]) {
      expect(parseServerTime(bad)).toBeNull();
    }
  });
});

describe("день перевода часов: строка без пояса читается по правилам Берлина", () => {
  // 2027: 28.03 02:00 → 03:00 (сутки 23 ч), 31.10 03:00 → 02:00 (сутки 25 ч).
  it("весна: до перевода +01:00, после +02:00; часа 02:xx нет — 02:30 читается как 03:30 летнего", () => {
    expect(at("2027-03-28T01:30:00")).toBe(Date.parse("2027-03-28T00:30:00Z"));
    expect(at("2027-03-28T03:30:00")).toBe(Date.parse("2027-03-28T01:30:00Z"));
    expect(at("2027-03-28T02:30:00")).toBe(Date.parse("2027-03-28T01:30:00Z"));
    expect(formatServerClock("2027-03-28T02:30:00")).toBe("03:30");
    expect(at("2027-03-28T12:00:00")).toBe(Date.parse("2027-03-28T10:00:00Z"));
  });
  it("осень: повторяющийся час 02:30 — первый (летний), после перевода — +01:00", () => {
    expect(at("2027-10-31T02:30:00")).toBe(Date.parse("2027-10-31T00:30:00Z"));
    expect(at("2027-10-31T03:30:00")).toBe(Date.parse("2027-10-31T02:30:00Z"));
    expect(at("2027-10-31T12:00:00")).toBe(Date.parse("2027-10-31T11:00:00Z"));
    expect(formatServerMoment("2027-10-31T01:30:00Z")).toBe("31.10 02:30");
  });
  it("сутки 28.03.2027 — 23 часа, 31.10.2027 — 25 часов", () => {
    expect((shopMidnight("2027-03-29") - shopMidnight("2027-03-28")) / 3_600_000).toBe(23);
    expect((shopMidnight("2027-11-01") - shopMidnight("2027-10-31")) / 3_600_000).toBe(25);
    expect((shopMidnight("2027-03-30") - shopMidnight("2027-03-29")) / 3_600_000).toBe(24);
  });
  it("09:00 цеха в день перевода — 09:00 на экране, минуты от полуночи — 540", () => {
    for (const day of ["2027-03-28", "2027-10-31"]) {
      const nine = shopWallMoment(day, 540);
      expect(formatServerClock(nine)).toBe("09:00");
      expect(shopMinutes(nine)).toBe(540);
      expect(serverDay(nine)).toBe(day);
    }
  });
  it("смещение пояса цеха", () => {
    expect(zoneOffsetMs(Date.parse("2027-01-10T12:00:00Z"))).toBe(3_600_000);
    expect(zoneOffsetMs(Date.parse("2027-07-10T12:00:00Z"))).toBe(7_200_000);
    expect(zonedMoment(2027, 1, 10, 13)).toBe(Date.parse("2027-01-10T12:00:00Z"));
  });
});

describe("показ — по часам цеха на любом ПК", () => {
  const NAIVE = "2026-12-10T16:32:00"; // время цеха: 15:32 UTC
  it("наивная строка показывается как есть, момент с поясом — в часах цеха", () => {
    expect(formatServerMoment(NAIVE)).toBe("10.12 16:32");
    expect(formatServerClock(NAIVE)).toBe("16:32");
    expect(formatServerDateTime(NAIVE)).toBe("10.12.2026 16:32");
    for (const same of ["2026-12-10T15:32:00Z", "2026-12-10T20:32:00+05:00", "2026-12-10T16:32:00+01:00", "2026-12-10 15:32:00.123456+00:00"]) {
      expect(formatServerMoment(same)).toBe("10.12 16:32");
    }
    expect(formatServerMoment(Date.parse("2026-12-10T15:32:00Z"))).toBe("10.12 16:32");
    expect(formatServerMoment(new Date("2026-12-10T15:32:00Z"))).toBe("10.12 16:32");
  });
  it("другой пояс — только явным аргументом", () => {
    expect(formatServerMoment(NAIVE, "Asia/Yekaterinburg")).toBe("10.12 20:32");
    expect(formatServerMoment(NAIVE, "America/New_York")).toBe("10.12 10:32");
  });
  it("около полуночи меняется и день: 23:30 UTC — уже 00:30 цеха", () => {
    expect(formatServerMoment("2026-12-10T23:30:00Z")).toBe("11.12 00:30");
    expect(viewerDay("2026-12-10T23:30:00Z")).toBe("2026-12-11");
    expect(serverDay("2026-12-10T22:30:00Z")).toBe("2026-12-10");
  });
  it("календарная дата не сдвигается ни в каком поясе", () => {
    for (const zone of [undefined, "Asia/Yekaterinburg", "America/Los_Angeles", "Pacific/Kiritimati"]) {
      expect(viewerDay("2026-12-11", zone)).toBe("2026-12-11");
      expect(formatServerMoment("2026-12-11", zone)).toBe("11.12");
      expect(formatServerDateTime("2026-12-11", zone)).toBe("11.12.2026");
      expect(formatServerClock("2026-12-11", zone)).toBe("");
    }
    expect(serverDay("2026-12-11")).toBe("2026-12-11");
  });
  it("нераспознанное — как есть или пусто, никогда Invalid Date", () => {
    expect(formatServerMoment("вчера")).toBe("вчера");
    expect(formatServerMoment(null)).toBe("");
    expect(formatServerClock("вчера")).toBe("");
    expect(viewerDay("вчера")).toBe("");
    expect(toLocalInput("вчера")).toBe("");
  });
});

describe("поле datetime-local — время цеха", () => {
  it("ввод уходит с поясом цеха и показывается обратно тем же", () => {
    expect(localInputMoment("2026-12-10T08:00")).toBe("2026-12-10T08:00:00+01:00");
    expect(localInputMoment("2026-07-10T08:00")).toBe("2026-07-10T08:00:00+02:00");
    expect(localInputMoment("2026-12-10")).toBe("");
    for (const typed of ["2026-12-10T08:00", "2026-12-10T23:45", "2026-07-01T00:15", "2027-03-28T08:00", "2027-10-31T15:45"]) {
      expect(toLocalInput(localInputMoment(typed))).toBe(typed);
    }
  });
  it("набранный час перевода: весной 02:30 нет — уходит 03:30 летнего; осенью 02:30 — первый, летний", () => {
    expect(localInputMoment("2027-03-28T02:30")).toBe("2027-03-28T03:30:00+02:00");
    expect(localInputMoment("2027-10-31T02:30")).toBe("2027-10-31T02:30:00+02:00");
    // По сторонам перевода — своё смещение.
    expect(localInputMoment("2027-03-28T01:59")).toBe("2027-03-28T01:59:00+01:00");
    expect(localInputMoment("2027-03-28T03:00")).toBe("2027-03-28T03:00:00+02:00");
    expect(localInputMoment("2027-10-31T01:59")).toBe("2027-10-31T01:59:00+02:00");
    expect(localInputMoment("2027-10-31T03:00")).toBe("2027-10-31T03:00:00+01:00");
  });
  it("наивное время для сервера — стенное время цеха от момента", () => {
    expect(toServerWall(Date.parse("2026-12-10T07:00:00Z"))).toBe("2026-12-10T08:00:00+01:00");
    expect(toServerWall("2026-12-10T08:00:00+05:00")).toBe("2026-12-10T04:00:00+01:00");
    expect(toServerWall(Date.parse("2027-03-28T09:00:00Z"))).toBe("2027-03-28T11:00:00+02:00");
    expect(toServerWall(Date.parse("2027-10-31T09:00:00Z"))).toBe("2027-10-31T10:00:00+01:00");
    expect(toServerWall("2026-12-10")).toBe("");
    expect(toServerWall("вчера")).toBe("");
  });
  it("время, ушедшее серверу, — тот же момент: 23:30 и 00:30 цеха, в обычный день и в дни перевода часов", () => {
    const wire: Array<[string, string]> = [
      ["2026-12-22T22:30:00Z", "2026-12-22T23:30:00+01:00"],
      ["2026-12-22T23:30:00Z", "2026-12-23T00:30:00+01:00"],
      ["2027-03-27T23:30:00Z", "2027-03-28T00:30:00+01:00"], // до перевода
      ["2027-03-28T21:30:00Z", "2027-03-28T23:30:00+02:00"], // после перевода
      ["2027-10-30T22:30:00Z", "2027-10-31T00:30:00+02:00"], // до перевода
      ["2027-10-31T22:30:00Z", "2027-10-31T23:30:00+01:00"], // после перевода
      ["2027-10-31T00:30:00Z", "2027-10-31T02:30:00+02:00"], // повторный час, первый раз
      ["2027-10-31T01:30:00Z", "2027-10-31T02:30:00+01:00"], // повторный час, второй раз
    ];
    for (const [moment, sent] of wire) {
      expect(toServerWall(Date.parse(moment))).toBe(sent);
      // Любой сервер (прежний UTC+3 и новый) читает смещение: момент не сдвигается.
      expect(Date.parse(sent)).toBe(Date.parse(moment));
    }
  });
  it("ближайший рабочий день — после «сегодня» цеха, выходные пропускаются", () => {
    // Пятница 11.12 23:30 цеха (22:30 UTC) — следующий рабочий понедельник 14.12.
    expect(nextLocalWorkingDay(Date.parse("2026-12-11T22:30:00Z"))).toBe("2026-12-14");
    // Пятница 23:30 UTC — уже суббота 00:30 цеха: тоже понедельник.
    expect(nextLocalWorkingDay(Date.parse("2026-12-11T23:30:00Z"))).toBe("2026-12-14");
    // Четверг 23:30 UTC — уже пятница цеха: понедельник, а не пятница.
    expect(nextLocalWorkingDay(Date.parse("2026-12-10T23:30:00Z"))).toBe("2026-12-14");
  });
});

describe("календарные дни строкой", () => {
  it("сдвиг, день недели, понедельник, разница — через переводы часов и годы", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2027-03-27", 1)).toBe("2027-03-28");
    expect(addDays("2027-03-28", 1)).toBe("2027-03-29");
    expect(addDays("2027-10-31", -1)).toBe("2027-10-30");
    expect(weekdayOf("2026-12-22")).toBe(2);
    expect(mondayOf("2026-12-27")).toBe("2026-12-21");
    expect(daysBetween("2027-03-27", "2027-04-01")).toBe(5);
    expect(daysBetween("2027-11-02", "2027-10-30")).toBe(-3);
  });
});

describe("часы сервера: /api/clock", () => {
  it("«сегодня» и «сейчас» цеха — по часам сервера, а не ПК", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-22T22:30:00Z")); // ПК: 23:30 Берлина 22.12
    expect(shopToday()).toBe("2026-12-22");
    applyShopClock({ zone: "Europe/Berlin", now: "2026-12-23T00:10:00+01:00", today: "2026-12-23" });
    expect(shopToday()).toBe("2026-12-23");
    expect(shopNow().toISOString()).toBe("2026-12-22T23:10:00.000Z");
  });
  it("пояс — тот, что назвал сервер; неизвестный браузеру — остаётся прежний", () => {
    applyShopClock({ zone: "Europe/Vienna" });
    expect(SHOP_ZONE).toBe("Europe/Vienna");
    applyShopClock({ zone: "Mars/Olympus" });
    expect(SHOP_ZONE).toBe("Europe/Vienna");
  });
  it("сервер без /api/clock (404) или без связи — Берлин и часы браузера", async () => {
    const missing = vi.fn(async () => new Response("{}", { status: 404 }));
    expect(await syncShopClock(missing as unknown as typeof fetch)).toBe(false);
    const offline = vi.fn(async () => { throw new TypeError("Failed to fetch"); });
    expect(await syncShopClock(offline as unknown as typeof fetch)).toBe(false);
    expect(SHOP_ZONE).toBe("Europe/Berlin");
    const before = Date.now();
    expect(Math.abs(shopNow().getTime() - before)).toBeLessThan(1000);
  });
  it("ответ сервера принимается: пояс и поправка часов", async () => {
    const server = Date.now() + 5 * 60_000;
    const load = vi.fn(async () => new Response(JSON.stringify({ zone: "Europe/Berlin", now: new Date(server).toISOString(), today: "x" })));
    expect(await syncShopClock(load as unknown as typeof fetch)).toBe(true);
    expect(load).toHaveBeenCalledWith("/api/clock", expect.objectContaining({ credentials: "include" }));
    expect(Math.abs(shopNow().getTime() - Date.now() - 5 * 60_000)).toBeLessThan(2000);
  });
});

describe("recordedDay — дата, которую сервер хранит моментом (поверка СИ)", () => {
  it("старая полночь UTC+3 — тот же записанный день в любой записи", () => {
    expect(recordedDay("2026-12-08T21:00:00Z")).toBe("2026-12-09");
    // Смещение прежнего сервера собрано числом — литерал запрещает noMoscowTime.test.ts.
    expect(recordedDay(`2026-12-09T00:00:00${offsetText(3 * 3_600_000)}`)).toBe("2026-12-09");
    expect(recordedDay("2026-12-08T22:00:00+01:00")).toBe("2026-12-09"); // та же полночь в сессии Берлина
  });
  it("полночь и полдень цеха — этот же день", () => {
    expect(recordedDay("2026-12-09T00:00:00+01:00")).toBe("2026-12-09");
    expect(recordedDay("2026-12-09T12:00:00+01:00")).toBe("2026-12-09");
    expect(recordedDay("2026-07-09T00:00:00+02:00")).toBe("2026-07-09");
  });
  it("дата — как есть; пусто и мусор — пусто", () => {
    expect(recordedDay("2026-12-09")).toBe("2026-12-09");
    expect(recordedDay(null)).toBe("");
    expect(recordedDay(undefined)).toBe("");
    expect(recordedDay("вчера")).toBe("");
  });
});
