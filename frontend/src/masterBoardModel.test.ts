import { describe, expect, it } from "vitest";
import { parseServerTime } from "./serverTime";
import type { ProductionOperation, ProductionShift, ProductionTask } from "./api";
import {
  absenceOver, appendStart, packLanes, dayHours, opProgress, daySlots, defaultPieces, earliestStart, handOverLoss, loadWindow, localClock, overrunsOn, planWindowText,
  remainderOf, requestedAt, shiftHours, shopDay, subLanes, timeToFraction, waitingLaunchable, workFinish, type LoadClock,
} from "./masterBoardModel";

const shift: ProductionShift = { weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30", breaks: [["13:00", "13:30"]], effective_hours: "7" };
const installer = "10000000-0000-0000-0000-000000000002";
const operation = {
  id: "op-1", position: 1, code: "CUT", stage: "Автомат резка + опрессовка", description: "",
  seconds_per_unit: "5.04", setup_seconds: "0", norm_seconds: 13680, operator_ids: [installer],
  planned_start: "2026-09-30T10:00:00", planned_finish: "2026-09-30T14:50:00", assigned_by: "Мастер",
  shares: [{ operator_id: installer, quantity: null, planned_start: "2026-09-30T10:00:00", planned_finish: "2026-09-30T14:50:00", started_at: null, finished_at: null }],
};
const task = {
  id: "task-1", number: "ПЗ-0002", version: 3, created_at: "2026-09-30T08:00:00", project: "713К.2.1", item: "КБ1",
  name: "", quantity: 2500, fulfillment_request_id: null, deadline: null, status: "Запущено", launched_by: "Мастер",
  handed_to: "", planned_start: null, planned_finish: null, assigned: 1,
  operations: [operation, { ...operation, id: "op-2", position: 2, code: "INS", stage: "Монтаж терминалов (А)", norm_seconds: 20160, operator_ids: [], shares: [], planned_start: null, planned_finish: null }],
} as unknown as ProductionTask;
const at = (value: string) => parseServerTime(value)!.getTime();
const clockOf = (value: number) => localClock(value);

describe("неделя монтажников: длинная операция в частично занятый день (скрин владельца, 30.09)", () => {
  it("ставит после работы дня и уводит хвост на следующий рабочий день", () => {
    const earliest = earliestStart(installer, task, task.operations[1], new Date("2026-09-30T09:47:00+02:00"));
    // Этап 2 не раньше своего этапа 1 у того же монтажника.
    expect(clockOf(earliest)).toBe("14:50");
    const start = appendStart(installer, "2026-09-30", [task], shift, "op-2", earliest);
    expect(start && clockOf(start)).toBe("14:50");
    // 5,6 ч чистых = 6 ч 24 мин на часах: 14:50–17:30 и хвост 01.10 9:00–12:44.
    const finish = workFinish(start!, 20160, shift, []);
    expect(shopDay(finish)).toBe("2026-10-01");
    expect(clockOf(finish)).toBe("12:44");
  });

  it("округляет «сейчас» вверх до четверти часа и перепрыгивает обед и выходные", () => {
    expect(clockOf(earliestStart(installer, task, task.operations[0], new Date("2026-09-30T09:47:00+02:00")))).toBe("10:00");
    expect(clockOf(appendStart(installer, "2026-10-01", [task], shift, "", at("2026-10-01T13:10:00"))!)).toBe("13:30");
    // Пятница 16:30 + 2 ч чистых (2 ч 18 мин на часах): до 17:30 час, остаток в понедельник 9:00–10:18.
    const finish = workFinish(at("2026-10-02T16:30:00"), 7200, shift, []);
    expect(shopDay(finish)).toBe("2026-10-05");
    expect(clockOf(finish)).toBe("10:18");
  });

  it("считает нераспределённые штуки только у раздробленной операции", () => {
    const split = { ...operation, shares: [{ ...operation.shares[0], quantity: 1500 }] };
    expect(remainderOf(task, split)).toBe(1000);
    expect(remainderOf(task, operation)).toBe(0);
    expect(remainderOf(task, task.operations[1])).toBe(2500);
  });

  it("последняя ячейка дня — неполный час до конца смены 17:30", () => {
    const slots = daySlots(installer, "2026-10-01", [task], shift);
    expect(slots.map((slot) => slot.start)).toEqual(["09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00"]);
    expect(slots[slots.length - 1].finish).toBe("17:30");
    expect(slots[4].pause).toBe("обед до 13:30");
  });

  it("показывает выбранную операцию в её часах, не считая занятостью (скрин владельца: «не выставилось»)", () => {
    const slots = daySlots(installer, "2026-09-30", [task], shift, "op-1");
    expect(slots.filter((slot) => slot.own).map((slot) => slot.start)).toEqual(["10:00", "11:00", "12:00", "13:00", "14:00"]);
    expect(slots.every((slot) => slot.busy.length === 0)).toBe(true);
  });

  it("по умолчанию добавляет нового монтажника к назначенным, а не вытесняет их", () => {
    // Операция целиком у одного: новому — половина, самому назначенному — его доля.
    expect(defaultPieces(task, operation)).toBe(1250);
    expect(defaultPieces(task, operation, installer)).toBe(2500);
    const split = { ...operation, shares: [{ ...operation.shares[0], quantity: 1500 }] };
    expect(defaultPieces(task, split)).toBe(1000);
    expect(defaultPieces(task, task.operations[1])).toBe(2500);
  });
});

describe("сетевой график: свои этапы монтажника, до которых операции есть дело", () => {
  const plan = (id: string, position: number, from: string, to: string, inputs: Array<{ operation_id: string; position: number; per_unit: string; transfer_batch: null }>) => ({
    ...operation, id, position, planned_start: `2026-09-30T${from}:00`, planned_finish: `2026-09-30T${to}:00`, inputs,
    shares: [{ operator_id: installer, quantity: null, planned_start: `2026-09-30T${from}:00`, planned_finish: `2026-09-30T${to}:00`, started_at: null, finished_at: null }],
  });
  const network = {
    ...task,
    operations: [
      plan("op-1", 1, "10:00", "11:00", []),
      plan("op-2", 2, "11:00", "15:00", []),
      { ...plan("op-3", 3, "09:00", "10:00", [{ operation_id: "op-1", position: 1, per_unit: "1", transfer_batch: null }]), operator_ids: [], shares: [] },
    ],
  } as unknown as ProductionTask;

  it("ждёт только свои входы: соседняя ветка с меньшим номером не задерживает", () => {
    const now = new Date("2026-09-30T09:00:00+02:00");
    expect(clockOf(earliestStart(installer, network, network.operations[2], now))).toBe("11:00");
  });

  it("ответ без входов операций — как цепочка: ждёт все меньшие номера", () => {
    const chain = { ...network, operations: network.operations.map((item) => ({ ...item, inputs: undefined })) } as unknown as ProductionTask;
    expect(clockOf(earliestStart(installer, chain, chain.operations[2], new Date("2026-09-30T09:00:00+02:00")))).toBe("15:00");
  });
});

// Владелец, 22.10: Рыбкина взяла ПФ 12 20.10 в 12:46 (план до 21.10 17:01, норма 10 ч на 500 шт) и не сдала —
// 22.10 её ячейка была пустой, и «Назначить» ставил новую работу с начала смены.
describe("затянувшаяся доля занимает монтажника от «сейчас» (loadWindow)", () => {
  const now = at("2026-10-22T09:00:00");
  const load: LoadClock = { now, holidays: [], absences: [] };
  const overdue = ({ output = "0", started = true, finished = false } = {}) => ({
    id: "task-12", number: "ПЗ-0012", version: 1, created_at: "2026-10-19T09:00:00", project: "713К.2.1", item: "КБ1",
    name: "", quantity: 500, status: "Запущено", handed_to: "", deadline: null,
    operations: [{
      id: "pf-12", position: 12, code: "PF", stage: "Ветвь X4 «А6», сторона А", description: "", etk_ops: [{ position: 1, code: "CUT", stage: "Резка" }],
      seconds_per_unit: "72", setup_seconds: "0", norm_seconds: 36000, operator_ids: [installer], required_quantity: "500",
      planned_start: "2026-10-20T12:46:00", planned_finish: "2026-10-21T17:01:00", assigned_by: "Мастер", state: Number(output) ? "в работе" : "не начата",
      fact: { good: output, defect: "0", processed: output },
      shares: [{
        operator_id: installer, quantity: 500, planned_start: "2026-10-20T12:46:00", planned_finish: "2026-10-21T17:01:00",
        started_at: started ? "2026-10-20T12:46:00" : null, finished_at: finished ? "2026-10-21T16:00:00" : null, output,
      }],
    }],
  }) as unknown as ProductionTask;

  it("ничего не сдано — весь день занят, место только 23.10 после остатка 10 ч", () => {
    expect(dayHours(installer, "2026-10-22", [overdue()], shift)).toBe(0);  // без «сейчас» — только истёкший план
    expect(dayHours(installer, "2026-10-22", [overdue()], shift, load)).toBeCloseTo(7);
    expect(appendStart(installer, "2026-10-22", [overdue()], shift, "", now, load)).toBeNull();
    // 10 ч чистых = 11 ч 26 мин на часах: 22.10 целиком и 23.10 до 12:26.
    expect(clockOf(appendStart(installer, "2026-10-23", [overdue()], shift, "", now, load)!)).toBe("12:26");
  });

  it("остаток — по несданным штукам, не меньше часа работы", () => {
    // Сдано 450: 50 × 72 с = 1 ч чистых = 1 ч 09 мин на часах.
    expect(clockOf(appendStart(installer, "2026-10-22", [overdue({ output: "450" })], shift, "", now, load)!)).toBe("10:09");
    // Сдано 490: 12 мин нормы, но держит час.
    expect(clockOf(appendStart(installer, "2026-10-22", [overdue({ output: "490" })], shift, "", now, load)!)).toBe("10:09");
  });

  it("сданная и не взятая доли не занимают день", () => {
    expect(clockOf(appendStart(installer, "2026-10-22", [overdue({ finished: true })], shift, "", now, load)!)).toBe("09:00");
    expect(clockOf(appendStart(installer, "2026-10-22", [overdue({ started: false })], shift, "", now, load)!)).toBe("09:00");
    expect(dayHours(installer, "2026-10-22", [overdue({ started: false })], shift, load)).toBe(0);
  });

  it("часы дня и подпись ячейки — «затянулось: ПФ 12 …»", () => {
    const slots = daySlots(installer, "2026-10-22", [overdue({ output: "450" })], shift, "", load);
    expect(slots[0].busy).toEqual(["затянулось: ПФ 12 · Ветвь X4 «А6», сторона А · 713К.2.1 · КБ1"]);
    expect(slots[1].busy).toHaveLength(1);
    expect(slots[2].busy).toHaveLength(0);
    expect(overrunsOn(installer, "2026-10-22", [overdue()], shift, load)).toEqual(["ПФ 12 · Ветвь X4 «А6», сторона А · 713К.2.1 · КБ1"]);
  });

  it("по календарю: в отгул затянувшаяся работа ждёт монтажника", () => {
    const away: LoadClock = { ...load, absences: [{ operator_id: installer, from_date: "2026-10-22", to_date: "2026-10-22", kind: "Отгул" }] };
    expect(dayHours(installer, "2026-10-22", [overdue({ output: "450" })], shift, away)).toBe(0);
    expect(clockOf(appendStart(installer, "2026-10-23", [overdue({ output: "450" })], shift, "", now, away)!)).toBe("10:09");
  });
});

// Прогресс операции для мастера: сдано / ждёт ОТК / план истёк / позже срока задания.
const PROGRESS_NOW = new Date("2026-10-05T12:00:00+02:00").getTime();

function progressOp(patch: Partial<ProductionOperation> & { id: string; position: number; stage: string }): ProductionOperation {
  return {
    code: "", description: "", seconds_per_unit: "1", setup_seconds: "0", norm_seconds: 600, operator_ids: [],
    planned_start: "2026-10-06T09:00:00", planned_finish: "2026-10-06T10:00:00", assigned_by: null, shares: [],
    required_quantity: "500", fact: { good: "0", defect: "0", processed: "0" }, wip: { ok: "0", closed: "0" }, state: "не начата",
    ...patch,
  };
}

function progressTask(id: string, project: string, operations: ProductionOperation[], patch: Partial<ProductionTask> = {}): ProductionTask {
  return {
    id, number: `ПЗ-${id}`, version: 1, created_at: "2026-10-01T08:00:00", project, item: "КБ1", name: "", quantity: 500,
    fulfillment_request_id: null, deadline: "2026-10-10", status: "Запущено", launched_by: "Мастер", handed_to: "",
    planned_start: null, planned_finish: null, assigned: 0, operations, ...patch,
  } as ProductionTask;
}

const progressTasks = [
  progressTask("1", "AAA", [
    progressOp({ id: "o1", position: 1, stage: "Резка", fact: { good: "250", defect: "0", processed: "250" }, wip: { ok: "0", closed: "50" }, state: "в работе" }),
    progressOp({ id: "o2", position: 2, stage: "Опрессовка", planned_start: "2026-10-04T09:00:00", planned_finish: "2026-10-04T12:00:00" }),
    progressOp({ id: "o3", position: 3, stage: "Пайка", planned_finish: "2026-10-12T10:00:00" }),
    progressOp({ id: "o4", position: 4, stage: "Сдача", fact: { good: "500", defect: "0", processed: "500" }, state: "выполнена" }),
  ]),
  progressTask("2", "BBB", [progressOp({ id: "o5", position: 1, stage: "Маркировка" })]),
];


describe("opProgress", () => {
  it("считает сдано, ждут ОТК и процент из полей API", () => {
    const progress = opProgress(progressTasks[0], progressTasks[0].operations[0], PROGRESS_NOW);
    expect(progress).toMatchObject({ required: 500, good: 250, waiting: 50, percent: 50, flags: ["wait"] });
  });

  it("не начато и план истёк только без факта и без «взял»", () => {
    expect(opProgress(progressTasks[0], progressTasks[0].operations[1], PROGRESS_NOW).flags).toEqual(["late"]);
    const taken = progressOp({ id: "x", position: 1, stage: "Резка", planned_start: "2026-10-04T09:00:00", shares: [{ operator_id: "u", quantity: null, planned_start: null, planned_finish: null, started_at: "2026-10-04T09:05:00", finished_at: null }] });
    expect(opProgress(progressTasks[0], taken, PROGRESS_NOW).flags).toEqual([]);
    expect(opProgress(progressTasks[0], progressTasks[0].operations[0], PROGRESS_NOW).flags).not.toContain("late");
  });

  it("позже срока задания — плановый конец после даты задания; у выполненной флагов нет", () => {
    expect(opProgress(progressTasks[0], progressTasks[0].operations[2], PROGRESS_NOW).flags).toEqual(["over"]);
    expect(opProgress(progressTasks[0], progressTasks[0].operations[3], PROGRESS_NOW)).toMatchObject({ percent: 100, flags: [] });
  });
});


describe("часы цеха на Ганте (walk 08.12; Берлин с 22.12.2026) — на любом ПК", () => {
  const days = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"];
  const finishedOp = { ...operation, id: "op-9", state: "выполнена", planned_start: "2026-12-08T17:19:00", planned_finish: "2026-12-08T17:19:00",
    shares: [{ ...operation.shares[0], planned_start: "2026-12-08T17:19:00", planned_finish: "2026-12-08T17:19:00", finished_at: "2026-12-08T17:19:00" }] };
  const doneTask = { ...task, operations: [finishedOp] } as unknown as ProductionTask;
  // Цех 18:01 (Берлин, зимой +01:00).
  const now = Date.parse("2026-12-08T18:01:00+01:00");

  // Положение на оси не зависит от пояса браузера: план — время цеха, день и смена — моменты цеха (Intl, пояс цеха).
  it("сделанное в 17:19 цеха — левее «сейчас» 18:01 цеха; день цеха — по календарю цеха", () => {
    const window = loadWindow(doneTask, finishedOp as never, finishedOp.shares[0] as never, shift)!;
    expect(window.start).toBe(Date.parse("2026-12-08T17:19:00+01:00"));
    expect(timeToFraction(window.start, days, shift)).toBeLessThan(timeToFraction(now, days, shift));
    expect(timeToFraction(Date.parse("2026-12-08T09:00:00+01:00"), days, shift)).toBeCloseTo(1 / 7);
    expect(shopDay(now)).toBe("2026-12-08");
    // 23:30 UTC 08.12 — уже 09.12 в цеху.
    expect(shopDay(Date.parse("2026-12-08T23:30:00Z"))).toBe("2026-12-09");
  });

  it("подписи и запрос серверу — по часам цеха; другой пояс — только явным аргументом", () => {
    expect(localClock(now)).toBe("18:01");
    expect(planWindowText("2026-12-08T09:00:00", "2026-12-08T12:00:00")).toBe("08.12 09:00–12:00");
    expect(planWindowText("2026-12-08T15:00:00", "2026-12-09T11:00:00")).toBe("08.12 15:00 – 09.12 11:00");
    expect(shiftHours("2026-12-08", shift).map((hour) => hour.label)).toEqual(["09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00"]);
    expect(planWindowText("2026-12-08T09:00:00", "2026-12-08T12:00:00", "America/New_York")).toBe("08.12 03:00–06:00");
    // Бросок на «09:00 смены» — это 09:00 цеха, какой бы ни был пояс браузера.
    expect(requestedAt(Date.parse("2026-12-08T09:00:00+01:00"))).toBe("2026-12-08T09:00:00+01:00");
    expect(requestedAt(Date.parse("2026-12-08T23:30:00Z"))).toBe("2026-12-09T00:30:00+01:00");
  });
});

describe("сутки перевода часов: 28.03.2027 — 23 часа, 31.10.2027 — 25 часов", () => {
  const week = (monday: string) => Array.from({ length: 7 }, (_, index) => {
    const date = new Date(`${monday}T00:00:00Z`);
    date.setUTCDate(date.getUTCDate() + index);
    return date.toISOString().slice(0, 10);
  });

  it("весна: день — колонка; 09:00 и 17:30 цеха — начало и конец колонки, полночь — граница; «сегодня» в своей колонке", () => {
    const days = week("2027-03-22"); // пн 22.03 … вс 28.03
    const sunday = days.indexOf("2027-03-28");
    // Смена в воскресенье (не рабочий день — ось всё равно его показывает).
    expect(timeToFraction(Date.parse("2027-03-28T07:00:00Z"), days, shift)).toBeCloseTo(sunday / 7); // 09:00 CEST
    expect(timeToFraction(Date.parse("2027-03-28T15:30:00Z"), days, shift)).toBeCloseTo((sunday + 1) / 7); // 17:30 CEST
    // 01:30 CET (до перевода) и 03:30 CEST (после) — тот же день, до смены: начало колонки.
    expect(timeToFraction(Date.parse("2027-03-28T00:30:00Z"), days, shift)).toBeCloseTo(sunday / 7);
    expect(timeToFraction(Date.parse("2027-03-28T01:30:00Z"), days, shift)).toBeCloseTo(sunday / 7);
    expect(shopDay(Date.parse("2027-03-27T23:30:00Z"))).toBe("2027-03-28");
    expect(shopDay(Date.parse("2027-03-28T21:59:00Z"))).toBe("2027-03-28");
    expect(shopDay(Date.parse("2027-03-28T22:00:00Z"))).toBe("2027-03-29");
    expect(requestedAt(Date.parse("2027-03-28T07:00:00Z"))).toBe("2027-03-28T09:00:00+02:00");
    expect(shiftHours("2027-03-28", shift).map((hour) => hour.label)[0]).toBe("09:00");
  });

  it("осень: 25-часовой день — одна колонка, повторный час 02:xx остаётся в нём", () => {
    const days = week("2027-10-25"); // пн 25.10 … вс 31.10
    const sunday = days.indexOf("2027-10-31");
    expect(timeToFraction(Date.parse("2027-10-31T08:00:00Z"), days, shift)).toBeCloseTo(sunday / 7); // 09:00 CET
    expect(timeToFraction(Date.parse("2027-10-31T16:30:00Z"), days, shift)).toBeCloseTo((sunday + 1) / 7); // 17:30 CET
    expect(shopDay(Date.parse("2027-10-31T00:30:00Z"))).toBe("2027-10-31"); // 02:30 CEST
    expect(shopDay(Date.parse("2027-10-31T01:30:00Z"))).toBe("2027-10-31"); // 02:30 CET
    expect(shopDay(Date.parse("2027-10-31T22:59:00Z"))).toBe("2027-10-31");
    expect(shopDay(Date.parse("2027-10-31T23:00:00Z"))).toBe("2027-11-01");
    expect(requestedAt(Date.parse("2027-10-31T08:00:00Z"))).toBe("2027-10-31T09:00:00+01:00");
  });

  it("работа через выходные с переводом: пятница 16:30 + 2 ч чистых — понедельник 10:18 цеха", () => {
    const spring = workFinish(Date.parse("2027-03-26T15:30:00Z"), 7200, shift, []); // пт 16:30 CET
    expect(shopDay(spring)).toBe("2027-03-29");
    expect(localClock(spring)).toBe("10:18");
    const autumn = workFinish(Date.parse("2027-10-29T14:30:00Z"), 7200, shift, []); // пт 16:30 CEST
    expect(shopDay(autumn)).toBe("2027-11-01");
    expect(localClock(autumn)).toBe("10:18");
  });
});

describe("подстроки Ганта и отсутствие под работой", () => {
  it("пересекающиеся полосы — по разным подстрокам, соседние — в одной", () => {
    expect(subLanes([{ start: 0.1, finish: 0.2 }, { start: 0.15, finish: 0.3 }, { start: 0.2, finish: 0.25 }, { start: 0.3, finish: 0.4 }]))
      .toEqual({ lane: [0, 1, 0, 0], count: 2 });
    // Шесть сделанных в один момент — шесть подстрок, каждая видна.
    expect(subLanes(Array.from({ length: 6 }, () => ({ start: 0.5, finish: 0.51 }))).count).toBe(6);
    expect(subLanes([]).count).toBe(1);
  });

  it("работа в дни отгула находится, соседние дни — нет", () => {
    const absences = [{ operator_id: installer, from_date: "2026-12-09", to_date: "2026-12-09", kind: "Отгул" }];
    expect(absenceOver(installer, Date.parse("2026-12-09T09:07:00+01:00"), Date.parse("2026-12-09T10:03:00+01:00"), absences)?.kind).toBe("Отгул");
    expect(absenceOver(installer, Date.parse("2026-12-08T09:00:00+01:00"), Date.parse("2026-12-08T17:00:00+01:00"), absences)).toBeUndefined();
    expect(absenceOver(installer, Date.parse("2026-12-10T09:00:00+01:00"), Date.parse("2026-12-10T09:00:00+01:00"), absences)).toBeUndefined();
    expect(absenceOver("other", Date.parse("2026-12-09T09:07:00+01:00"), Date.parse("2026-12-09T10:03:00+01:00"), absences)).toBeUndefined();
  });
});

describe("«Отдать в ЖУК»: что снимется", () => {
  it("все доли всех этапов, период плана, взятое в работу и сданное", () => {
    const other = "10000000-0000-0000-0000-000000000003";
    const handed = {
      ...task, quantity: 100,
      operations: [
        { ...operation, required_quantity: "100", fact: { good: "100", defect: "0", processed: "100" }, state: "выполнена",
          shares: [{ ...operation.shares[0], planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T11:00:00", finished_at: "2026-12-08T11:00:00" }] },
        { ...operation, id: "op-2", position: 2, stage: "Опрессовка терминалов (В)", required_quantity: "100", fact: { good: "60", defect: "0", processed: "60" },
          operator_ids: [installer, other], shares: [
            { operator_id: installer, quantity: 60, planned_start: "2026-12-08T11:00:00", planned_finish: "2026-12-09T10:00:00", started_at: "2026-12-08T11:05:00", finished_at: null },
            { operator_id: other, quantity: 40, planned_start: "2026-12-09T09:07:00", planned_finish: "2026-12-09T10:03:00", started_at: null, finished_at: null },
          ] },
      ],
    } as unknown as ProductionTask;
    const loss = handOverLoss(handed, [{ id: installer, name: "Волков", site: "ЦАР" }, { id: other, name: "Смирнова", site: "ЦАР" }]);
    expect(loss).toMatchObject({ shares: 3, people: ["Волков", "Смирнова"], taken: ["Волков — этап 2 «Опрессовка терминалов (В)»"],
      made: ["этап 1 — 100 из 100", "этап 2 — 60 из 100"] });
    expect([loss.from, loss.to]).toEqual([Date.parse("2026-12-08T09:00:00+01:00"), Date.parse("2026-12-09T10:03:00+01:00")]);
    expect(handOverLoss({ ...task, operations: [] } as unknown as ProductionTask, [])).toMatchObject({ shares: 0, from: null, made: [] });
  });
});

describe("кучки наложенных полос", () => {
  it("до трёх подстрок — подстроками, плотнее — одна полоса «N работ» не уже минимума", () => {
    const three = [{ start: 0.1, finish: 0.2 }, { start: 0.12, finish: 0.2 }, { start: 0.14, finish: 0.2 }, { start: 0.5, finish: 0.6 }];
    expect(packLanes(three, 3, 0.03)).toMatchObject({ count: 3 });
    expect(packLanes(three, 3, 0.03).items.every((item) => item.members.length === 1)).toBe(true);
    const pile = [...Array.from({ length: 6 }, () => ({ start: 0.5, finish: 0.51 })), { start: 0.7, finish: 0.8 }];
    const packed = packLanes(pile, 3, 0.03);
    expect(packed.count).toBe(1);
    expect(packed.items).toHaveLength(2);
    expect(packed.items[0]).toMatchObject({ members: [0, 1, 2, 3, 4, 5], start: 0.5 });
    expect(packed.items[0].finish).toBeCloseTo(0.53);
    // План, работа и предложения не сливаются: своей подстрокой рядом с «N работ» сделанного.
    const kept = packLanes(pile, 3, 0.03, (index) => index === 2);
    expect(kept.count).toBe(2);
    expect(kept.items.map((item) => item.members)).toEqual(expect.arrayContaining([[2], [0, 1, 3, 4, 5], [6]]));
  });
});

describe("КБ к запуску: остаток сервера и задания доски", () => {
  const item = { project: "811К.1", index: "КБ1", run: "5", launched: 4, written_off: 1, remainder: 1 };
  const job = (quantity: number, status = "Запущено") => ({ ...task, project: "811К.1", item: "КБ1", quantity, status }) as ProductionTask;

  it("задание на 5 идёт, одну списал ОТК — КБ к запуску; замену запустили — уже нет, хотя остаток ещё не перечитан", () => {
    expect(waitingLaunchable([item], [job(5)])).toEqual([item]);
    expect(waitingLaunchable([item], [job(5), job(1)])).toEqual([]);
  });

  it("выполненное задание остаток сервера не съедает: недостача и списанное в нём уже учтены", () => {
    expect(waitingLaunchable([item], [job(5, "Выполнено")])).toEqual([item]);
    expect(waitingLaunchable([{ ...item, launched: 5, written_off: 0, remainder: 0 }], [job(5, "Выполнено")])).toEqual([]);
  });

  it("ответ без остатка считается по-прежнему: тираж минус запущенное", () => {
    const old = { project: "811К.1", index: "КБ1", run: "5", launched: 4 };
    expect(waitingLaunchable([old], [])).toEqual([old]);
    expect(waitingLaunchable([old], [job(5)])).toEqual([]);
    expect(waitingLaunchable([{ ...old, run: "", launched: 0 }], [])).toHaveLength(1);
    expect(waitingLaunchable([{ ...old, run: "", launched: 0, written_off: 0, remainder: null }], [job(1)])).toEqual([]);
  });
});
