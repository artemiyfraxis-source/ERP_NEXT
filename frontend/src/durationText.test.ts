import { describe, expect, it } from "vitest";
import { exactSecondsText, minutesText, secondsText } from "./durationText";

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

describe("exactSecondsText (экран листа)", () => {
  it("до 10 с — с десятой, дальше как secondsText", () => {
    expect(plain(exactSecondsText(3.5))).toBe("3,5 с");
    expect(plain(exactSecondsText("6,5"))).toBe("6,5 с");
    expect(plain(exactSecondsText(12))).toBe("12 с");
    expect(plain(exactSecondsText(98))).toBe("1 мин 38 с");
    expect(plain(exactSecondsText(4))).toBe("4 с");
    expect(plain(exactSecondsText(3.96))).toBe("4 с");
  });
  it("числа секунд не меняются: от 10 с совпадает с secondsText, печатный secondsText прежний", () => {
    for (const value of [10, 12, 33.4, 59, 98, 600, 2880]) expect(exactSecondsText(value)).toBe(secondsText(value));
    for (const [value, text] of [[3.5, "4 с"], [6.5, "7 с"], [4, "4 с"]] as const) expect(plain(secondsText(value))).toBe(text);
  });
  it("нет времени — пусто", () => {
    for (const empty of [null, undefined, "", "abc", 0, -1, NaN]) expect(exactSecondsText(empty)).toBe("");
  });
});
