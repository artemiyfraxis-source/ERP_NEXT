import { describe, expect, it } from "vitest";
import { instant, orderQueue, queueDay, shopDay, startRank } from "./ProductionQueue";
import type { ProductionOperation } from "./api";

describe("shop day and queue headers (walk 08.12, OP-2)", () => {
  it("takes the shop's Moscow calendar day, not the viewer's clock", () => {
    // 22:30 in Berlin on 08.12 is already 09.12 at the shop.
    expect(shopDay(new Date("2026-12-08T21:30:00Z"))).toBe("2026-12-09");
    expect(shopDay("2026-12-09T00:30:00")).toBe("2026-12-09");
    expect(shopDay("2026-12-10")).toBe("2026-12-10");
    expect(shopDay(null)).toBeNull();
  });

  it("turns a naive server time into a Moscow instant", () => {
    expect(instant("2026-12-09T14:46:40")).toBe("2026-12-09T11:46:40.000Z");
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
