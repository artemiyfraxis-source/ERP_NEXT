import { expect, it } from "vitest";
import { isBusinessDay, nextBusinessDay } from "./rfqWorkdays";

it("weekends and ТК РФ art. 112 holidays are not business days", () => {
  expect(isBusinessDay("2026-12-12")).toBe(false); // Saturday
  expect(isBusinessDay("2026-12-13")).toBe(false); // Sunday
  expect(isBusinessDay("2026-12-14")).toBe(true); // Monday
  expect(isBusinessDay("2026-01-01")).toBe(false);
  expect(isBusinessDay("2026-05-01")).toBe(false);
  expect(isBusinessDay("2026-11-04")).toBe(false);
});

it("snaps the deadline forward, never back", () => {
  // «до 13.12» Sunday → Monday 14.12, not Friday 11.12
  expect(nextBusinessDay("2026-12-13")).toBe("2026-12-14");
  expect(nextBusinessDay("2026-12-12")).toBe("2026-12-14");
  expect(nextBusinessDay("2026-12-14")).toBe("2026-12-14");
  // 1 May 2026 is Friday holiday → next Monday 4 May (2–3 weekend)
  expect(nextBusinessDay("2026-05-01")).toBe("2026-05-04");
});
