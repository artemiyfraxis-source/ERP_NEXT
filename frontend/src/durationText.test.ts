import { describe, expect, it } from "vitest";
import { minutesText, secondsText } from "./durationText";

const plain = (value: string) => value.replace(/ /g, " ");

describe("durationText", () => {
  it("секунды: до минуты — секунды, дальше минуты и секунды", () => {
    expect(plain(secondsText(48))).toBe("48 с");
    expect(plain(secondsText("200"))).toBe("3 мин 20 с");
    expect(plain(secondsText(2880))).toBe("48 мин");
  });

  it("минуты: от часа — целые минуты, без дробных", () => {
    expect(plain(minutesText(48))).toBe("48 мин");
    expect(plain(minutesText(550))).toBe("9 ч 10 мин");
    expect(plain(minutesText("616,67"))).toBe("10 ч 17 мин");
    expect(minutesText(616.67)).not.toMatch(/,\d/);
  });

  it("неразрывный пробел между числом и единицей", () => {
    expect(minutesText(48)).toBe("48 мин");
  });

  it("нет времени — пустая строка", () => {
    for (const empty of [null, undefined, "", "abc", 0, -5, NaN]) {
      expect(secondsText(empty)).toBe("");
      expect(minutesText(empty)).toBe("");
    }
  });
});
