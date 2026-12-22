import { afterEach, expect, it } from "vitest";
import fixture from "./fixtures/ds1071OpenEndKb2.json";
import type { ProjectTechcard, TechcardRevision } from "./api";
import { currentRevisionStamp, etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { formatDate, formatDay, formatMoment } from "./format";
import { etkRevisionLine } from "./ProjectEtk";
import { passportText } from "./RegistryKbCard";
import type { RegistryItem } from "./productionRegistryApi";
import { formatServerClock, formatServerDateTime, resetShopClock, serverDay, toLocalInput } from "./serverTime";

/* Выданный документ печатает время, с которым выдан (сервер хранит его штампом без пояса, миграция 0271). Момент той же
   выдачи по часам цеха — другое время и другой день: 01:30 прежних часов — 23:30 накануне в Берлине. */
const MOMENT = "2026-11-30T23:30:00+01:00", STAMP = "2026-12-01T01:30:00";
const operation = { position: 1, code: "CUT", type: "cutWire", card: { name: "Резка", steps: [{ kind: "Операция", text: "Отрезать" }] } };
const card = { id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 2, status: "Выдана", issued_at: MOMENT, issued_local: STAMP,
  updated_at: "2026-12-05T10:00:00+01:00", document: { kit: { part_quantity: "4" }, operations: [operation] } } as unknown as ProjectTechcard;
const revision = (number: number, own: Partial<TechcardRevision> = {}): TechcardRevision =>
  ({ id: `r${number}`, revision: number, reason: "Правка", actor_name: "Технолог", occurred_at: MOMENT, issued_local: STAMP, document: {}, ...own });
const cover = (revisions: TechcardRevision[], own: Partial<ProjectTechcard> = {}) => JSON.stringify(etkPrintPages({ ...card, ...own }, revisions)[0]);

afterEach(() => resetShopClock());

it("лист ЭТК печатает штамп ревизии — в шапке, в журнале ревизий и на листе рабочего места", () => {
  const page = cover([revision(1), revision(2)]);
  expect(page).toContain("ревизия 2 от 01.12.2026 01:30");
  expect(page.match(/01\.12\.2026 01:30/g)).toHaveLength(3);
  expect(page).not.toContain("30.11.2026");
  const sheet = etkStationDocumentHtml("Лист", card, { revisions: [revision(2)] });
  expect(sheet).toContain("01.12.2026 01:30");
  expect(sheet).not.toContain("30.11.2026");
});

it("ревизия, выпущенная по прежним часам (UTC+3), печатается по Берлину так же, как печаталась тогда", () => {
  const document = fixture as unknown as Record<string, unknown>;
  const old = [["2026-10-20T00:15:07+03:00", "2026-10-20T00:15:07"], ["2026-12-01T00:30:00+03:00", "2026-12-01T00:30:00"], ["2026-12-02T14:05:59.123456+03:00", "2026-12-02T14:05:59.123456"]];
  const print = (stamped: boolean) => {
    const revisions = old.map(([moment, local], index) => revision(index + 1, { occurred_at: moment, issued_local: stamped ? local : undefined }));
    const own = { ...card, document, revision: 3, updated_at: "2026-12-05T10:00:00+03:00" };
    // Когда печатали лист («Напечатано …») — время печати, а не документа.
    return [JSON.stringify(etkPrintPages(own, revisions)), etkStationDocumentHtml("Лист", own, { revisions }).replace(/Напечатано[^<]*/g, "")];
  };
  resetShopClock("Asia/Istanbul");
  const before = print(false);
  resetShopClock();
  expect(print(true)).toEqual(before);
  expect(print(false)).not.toEqual(before);      // без штампа — другое время, у ночных и другой день
});

it("журнал ревизий не открыт сотруднику («Мои задания», окно ПФ): лист, печать и строка ревизии — тем же штампом, что у технолога", () => {
  const own = { ...card, revision_local: STAMP };
  const journal = [revision(1), revision(2)];
  expect(cover([], own)).toContain("ревизия 2 от 01.12.2026 01:30");
  expect(cover([], own)).not.toMatch(/05\.12\.2026|30\.11\.2026/);
  expect(etkStationDocumentHtml("Лист", own, {})).toBe(etkStationDocumentHtml("Лист", card, { revisions: journal }));
  expect(etkRevisionLine(own, [], formatDate)).toBe(etkRevisionLine(card, journal, formatDate));
  // Журнал есть — берётся он; нет ни журнала, ни штампа (прежний сервер) — обновление карты.
  expect(currentRevisionStamp({ ...own, revision_local: "2026-01-01T00:00:00" }, journal)).toBe(STAMP);
  expect(currentRevisionStamp(card, [])).toBe("2026-12-05T10:00:00+01:00");
  // Записи в журнале нет вовсе: у ревизии 1 это время выдачи карты, у следующих — только обновление карты.
  expect(currentRevisionStamp({ ...card, revision: 1 }, [])).toBe(STAMP);
  expect(currentRevisionStamp({ ...card, revision: 1, issued_local: undefined }, [])).toBe("2026-12-05T10:00:00+01:00");
  expect(currentRevisionStamp({ ...card, revision_local: null }, [revision(1)])).toBe("2026-12-05T10:00:00+01:00");
});

it("задание по закреплённой ревизии: лист и печать называют ревизию показанного документа — её номер и её дату", () => {
  // Карта уже на ревизии 2 (17.12), сервер отдал заданию документ, номер и штамп ревизии 1.
  const pinned = { ...card, revision: 1, revision_local: STAMP, updated_at: "2026-12-17T10:00:00+01:00" };
  const journal = [revision(1), revision(2, { occurred_at: "2026-12-17T10:00:00+01:00", issued_local: "2026-12-17T10:00:00" })];
  for (const revisions of [[], journal]) {                     // монтажнику журнал не открыт, технологу открыт
    expect(etkRevisionLine(pinned, revisions, formatDate)).toBe("ревизия 1 от 01.12.2026 01:30");
    expect(etkPrintPages(pinned, revisions)[0].subtitle).toContain("ревизия 1 от 01.12.2026 01:30");
    const sheet = etkStationDocumentHtml("Лист", pinned, { revisions });
    expect(sheet).toContain("01.12.2026 01:30");
    expect(sheet).not.toContain("17.12.2026");
  }
});

it("ответ прежнего сервера — без штампа — печатается по моменту, как раньше; без журнала — по обновлению карты", () => {
  expect(cover([revision(2, { issued_local: undefined })])).toContain("ревизия 2 от 30.11.2026 23:30");
  expect(cover([revision(2, { issued_local: null })])).toContain("ревизия 2 от 30.11.2026 23:30");
  expect(cover([])).toContain("ревизия 2 от 05.12.2026 10:00");
});

it("строка ревизии и паспорт изделия показывают штамп", () => {
  expect(etkRevisionLine(card, [revision(2)], formatDate)).toBe("ревизия 2 от 01.12.2026 01:30 · первый выпуск 01.12.2026");
  expect(etkRevisionLine({ ...card, issued_local: undefined }, [revision(2, { issued_local: undefined })], formatDate))
    .toBe("ревизия 2 от 30.11.2026 23:30 · первый выпуск 30.11.2026");
  const row = { passport: { version: 1, issued_at: MOMENT, issued_local: STAMP, pdf_url: "", public_url: "" } } as RegistryItem;
  expect(passportText(row)).toBe("выдан 01.12.2026");
  expect(passportText({ ...row, passport: { version: 2, issued_at: MOMENT, pdf_url: "", public_url: "" } })).toBe("выдан 30.11.2026 · вер. 2");
});

it("штамп без пояса показывается как записан — в любом поясе цеха", () => {
  for (const zone of ["Europe/Berlin", "Asia/Tokyo", "America/New_York"]) {
    resetShopClock(zone);
    for (const [stamp, day, time] of [[STAMP, "01.12.2026", "01:30"], ["2026-10-25T02:30:15.123456", "25.10.2026", "02:30"], ["2027-10-31 02:30:00", "31.10.2027", "02:30"]]) {
      expect(formatServerDateTime(stamp), zone).toBe(`${day} ${time}`);
      expect(formatDate(stamp), zone).toBe(`${day} ${time}`);
      expect(formatMoment(stamp), zone).toBe(`${day.slice(0, 5)} ${time}`);
      expect([formatServerClock(stamp), formatDay(stamp)], zone).toEqual([time, day]);
      expect(formatDay(serverDay(stamp)), zone).toBe(day);
      expect(toLocalInput(stamp), zone).toBe(`${stamp.slice(0, 10)}T${time}`);
    }
  }
  resetShopClock("Asia/Tokyo");
  expect(formatServerDateTime(MOMENT)).toBe("01.12.2026 07:30");      // момент с поясом — по часам цеха, как раньше
});
