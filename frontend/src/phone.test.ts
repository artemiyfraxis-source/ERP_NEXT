import { describe, expect, it } from "vitest";
import { normalizePhone } from "./phone";

describe("normalizePhone", () => {
  it.each(["8 (903) 111-22-33", "89031112233", "+7(903)1112233", "903 111 22 33", "9031112233", "+7 903 111-22-33"])(
    "%s -> +7 903 111-22-33", (raw) => expect(normalizePhone(raw)).toBe("+7 903 111-22-33"));
  it.each(["12-34-56", "+7 903 111-22-33 доб 5", "+7 903 1112233, +7 903 1112244", "+44 20 7946 0958 11", "", "  "])(
    "leaves %j as is", (raw) => expect(normalizePhone(raw)).toBe(raw.trim()));
});
