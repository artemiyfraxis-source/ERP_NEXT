import { expect, it } from "vitest";
import cases from "./__fixtures__/deliveryConflicts.json";
import { deliveryConflicts } from "./deliveryConflicts";

/* Та же таблица, что у `delivery_conflicts` сервера (`backend/tests/shipping/test_pickup_every_path.py`): правило одно. */
it.each(cases)("$case", ({ ours, theirs, differ }) => {
  expect(deliveryConflicts(ours, theirs)).toEqual(differ);
  expect(deliveryConflicts(theirs, ours)).toEqual(differ);
});

it("сверяет только названные поля: без способа доставки самовывоз не расходится ни с чем", () => {
  const pickup = { terms: "САМОВЫВОЗ" }, trip = { terms: "ДОСТАВКА ТК", carrier: "СДЭК", track_number: "1" };
  expect(deliveryConflicts(pickup, trip, ["carrier"])).toEqual([]);
  expect(deliveryConflicts({ ...trip, track_number: "2" }, trip, ["track_number"])).toEqual(["track_number"]);
});
