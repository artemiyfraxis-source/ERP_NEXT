import { expect, it } from "vitest";
import { stripText } from "./Ob019Queue";

it("words the ETK strip the server sends as text, with a comma or a number too", () => {
  expect(stripText({ strip_front_mm: "5", strip_back_mm: "6.5" })).toBe("5 / 6,5 мм");
  expect(stripText({ strip_front_mm: "5,25", strip_back_mm: null })).toBe("5,25 / — мм");
  expect(stripText({ strip_front_mm: 4 as unknown as string, strip_back_mm: "" })).toBe("4 / — мм");
  expect(stripText({})).toBe("—");
});
