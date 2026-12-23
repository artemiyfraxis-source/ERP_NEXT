import { act, renderHook } from "@testing-library/react";
import { expect, it } from "vitest";
import { useByHand } from "./vnaTyped";

const start = (key: string, recordedAt: string | null) => renderHook(({ key, recordedAt }) => useByHand(key, recordedAt), { initialProps: { key, recordedAt } });

it("a chain set by hand on an already recorded assembly is not written anywhere: it counts until the next record of the same item", () => {
  const { result, rerender } = start("own", "09:00");
  expect(result.current[0]).toEqual({ choice: false, number: false });
  act(() => result.current[1]({ choice: true, number: true }));
  rerender({ key: "own", recordedAt: "09:00" });
  expect(result.current[0]).toEqual({ choice: true, number: true });
  rerender({ key: "own", recordedAt: "09:40" });   // записано с тем, что выбрали
  expect(result.current[0]).toEqual({ choice: false, number: false });
});

it("another item that was recorded earlier takes nothing with it: the typed number stays typed", () => {
  const { result, rerender } = start("own", null);
  act(() => result.current[1]({ number: true }));
  rerender({ key: "si", recordedAt: "09:00" });
  expect(result.current[0].number).toBe(true);
  act(() => result.current[1]({ choice: false }));
  expect(result.current[0].number).toBe(true);
});
