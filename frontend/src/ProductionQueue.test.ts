import { describe, expect, it } from "vitest";
import { instant, nextHint, orderQueue, queueDay, reachableOf, shopDay, startRank, zeroWindow } from "./ProductionQueue";
import type { ProductionOperation, ProductionTask } from "./api";
import type { CuttingGroup } from "./cuttingGroups";

describe("shop day and queue headers (walk 08.12, OP-2)", () => {
  it("takes the shop's calendar day, not the viewer's clock", () => {
    // 18:30 in New York on 08.12 is already 09.12 at the shop (00:30, Berlin).
    expect(shopDay(new Date("2026-12-08T23:30:00Z"))).toBe("2026-12-09");
    expect(shopDay(new Date("2026-12-08T22:30:00Z"))).toBe("2026-12-08");
    expect(shopDay("2026-12-09T00:30:00")).toBe("2026-12-09");
    expect(shopDay("2026-12-10")).toBe("2026-12-10");
    expect(shopDay(null)).toBeNull();
  });

  it("turns a naive server time into the shop's instant (Berlin, +01:00 in winter, +02:00 in summer)", () => {
    expect(instant("2026-12-09T14:46:40")).toBe("2026-12-09T13:46:40.000Z");
    expect(instant("2026-07-09T14:46:40")).toBe("2026-07-09T12:46:40.000Z");
    expect(instant(null)).toBeNull();
  });

  it("names days and splits a past day into started and overdue", () => {
    const today = "2026-12-09";
    expect(queueDay("2026-12-09T09:00:00", { running: false, started: false, today }).title).toBe("Сегодня · 09.12, среда");
    expect(queueDay("2026-12-10T09:00:00", { running: false, started: false, today }).title).toBe("Завтра · 10.12, четверг");
    expect(queueDay("2026-12-08T09:00:00", { running: false, started: true, today }).title).toBe("Начато ранее · 08.12, вторник");
    expect(queueDay("2026-12-08T09:00:00", { running: false, started: false, today }).title).toBe("Просрочено · план 08.12");
    expect(queueDay("2026-12-10T09:00:00", { running: true, started: true, today }).title).toBe("Сейчас в работе");
    expect(queueDay(null, { running: false, started: false, today }).title).toBe("Без плана");
  });

  it("orders running first, then by day, startable before waiting, then by plan", () => {
    const today = "2026-12-09";
    const card = (name: string, start: string | null, rank: number, running = false, started = false) =>
      ({ name, ...queueDay(start, { running, started, today }), rank, start: start ? Date.parse(start) : Infinity });
    const ordered = orderQueue([
      card("waiting-today", "2026-12-09T08:00:00", 1),
      card("tomorrow", "2026-12-10T08:00:00", 0),
      card("startable-today", "2026-12-09T12:00:00", 0),
      card("running-tomorrow", "2026-12-10T09:00:00", 0, true),
      card("overdue", "2026-12-08T08:00:00", 0),
      card("started-earlier", "2026-12-08T10:00:00", 1, false, true),
      card("no-plan", null, 0),
    ]).map((item) => item.name);
    expect(ordered).toEqual(["running-tomorrow", "started-earlier", "overdue", "startable-today", "waiting-today", "tomorrow", "no-plan"]);
  });

  it("breaks a full tie by the card key, so equal cards keep their place between refreshes", () => {
    const same = { day: 0, part: 0, rank: 0, start: 1 };
    expect(orderQueue([{ ...same, key: "b" }, { ...same, key: "a" }, { ...same, key: "c" }]).map((item) => item.key)).toEqual(["a", "b", "c"]);
    expect(orderQueue([{ ...same, key: "c" }, { ...same, key: "a" }, { ...same, key: "b" }]).map((item) => item.key)).toEqual(["a", "b", "c"]);
  });

  it("heads a past-day group started by another operator «Начато ранее», not «Просрочено»", () => {
    expect(queueDay("2026-12-08T09:00:00", { running: false, started: true, today: "2026-12-09" }).title).toMatch(/^Начато ранее/);
  });

  it("ranks a card waiting for its input stage after a startable one", () => {
    const op = (first: boolean, state?: string) => ({ first, readiness: state ? { state } : null }) as unknown as ProductionOperation;
    expect(startRank(op(true, "waiting_stage"))).toBe(0);
    expect(startRank(op(false, "ready"))).toBe(0);
    expect(startRank(op(false, "waiting_stage"))).toBe(1);
    expect(startRank(op(false, "waiting_master"))).toBe(1);
  });
});

describe("walk 17.12 (OP-QUEUE)", () => {
  it("MYOPS-16: equal starts keep task then operation position order, not the random card key", () => {
    const same = { day: 0, part: 0, rank: 0, start: 1 };
    const ordered = orderQueue([
      { ...same, key: "f", order: "ПЗ-0003", position: 4 }, { ...same, key: "a", order: "ПЗ-0003", position: 6 },
      { ...same, key: "z", order: "ПЗ-0003", position: 7 }, { ...same, key: "b", order: "ПЗ-0003", position: 5 },
      { ...same, key: "c", order: "ПЗ-0002", position: 9 },
    ]);
    expect(ordered.map((item) => `${item.order}/${item.position}`)).toEqual(["ПЗ-0002/9", "ПЗ-0003/4", "ПЗ-0003/5", "ПЗ-0003/6", "ПЗ-0003/7"]);
    expect(orderQueue([{ ...same, key: "x", order: "ПЗ-0010" }, { ...same, key: "y", order: "ПЗ-0009" }]).map((item) => item.order)).toEqual(["ПЗ-0009", "ПЗ-0010"]);
  });

  it("MYOPS-18: a zero-length plan window means no norm, not an overdue plan", () => {
    expect(zeroWindow("2026-12-17T09:00:00", "2026-12-17T09:00:00")).toBe(true);
    expect(zeroWindow("2026-12-17T09:00:00", "2026-12-17T09:30:00")).toBe(false);
    expect(zeroWindow(null, "2026-12-17T09:00:00")).toBe(false);
  });

  it("MYOPS-01: «из» is the server's reachable quantity, the required one for an old answer", () => {
    const task = { quantity: 100 } as ProductionTask;
    expect(reachableOf(task, { required_quantity: "100", reachable_quantity: "97" } as ProductionOperation)).toBe(97);
    expect(reachableOf(task, { required_quantity: "100" } as ProductionOperation)).toBe(100);
  });

  it("names the running group's own button in the «Дальше» hint", () => {
    const group = (extra: Partial<CuttingGroup>) => ({ id: "g", recipe_version: 1, kind: "cut", rows: [], ...extra }) as unknown as CuttingGroup;
    expect(nextHint({ cutting_group_id: null }, [])).toBe("Следующую работу можно начать после «Сдать…»");
    expect(nextHint({ cutting_group_id: "g" }, [group({})])).toBe("Следующую работу можно начать после «Готово…» в группе");
    expect(nextHint({ cutting_group_id: "g" }, [group({ kind: "labels" })])).toBe("Следующую работу можно начать после «Сдать…» в группе");
    expect(nextHint({ cutting_group_id: "g" }, [group({ recipe_version: 3 })])).toBe("Следующую работу можно начать, когда группа будет сделана");
  });
});
