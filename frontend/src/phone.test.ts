import { describe, expect, it } from "vitest";
import { canonicalPhone, canonicalTrack, normalizePhone, normalizeTrack, phoneProblem, trackProblem, trackWarning } from "./phone";

describe("телефон", () => {
  it.each(["8 (903) 111-22-33", "89031112233", "+7(903)1112233", "903 111 22 33", "9031112233", "+7 903 111-22-33", "+7 900 555-01-91"])(
    "%s -> одна каноническая форма", (raw) => expect(canonicalPhone(raw)).toMatch(/^\+7 \d{3} \d{3}-\d{2}-\d{2}$/));
  it("«8 (900) 555 01 91» и «+7 900 555-01-91» — один и тот же номер", () => {
    expect(canonicalPhone("8 (900) 555 01 91")).toBe("+7 900 555-01-91");
    expect(canonicalPhone("+7 900 555-01-91")).toBe("+7 900 555-01-91");
  });
  it("добавочный сохраняется", () => {
    expect(canonicalPhone("+7 495 123-45-67 доб. 123")).toBe("+7 495 123-45-67 доб. 123");
    expect(canonicalPhone("8 495 1234567 доб 5")).toBe("+7 495 123-45-67 доб. 5");
  });
  it("иностранный номер с + и 8–15 цифрами не отвергается", () => {
    expect(canonicalPhone("+44 20 7946 0958")).toBe("+44 20 7946 0958");
    expect(canonicalPhone("+49 30 1234567")).toBe("+49 30 1234567");
  });
  it.each(["Самовывоз", "12-34-56", "+7 903 111", "+1234567", "+0000000000", "abc", "89031112"])(
    "%j — отказ с текстом", (raw) => { expect(canonicalPhone(raw)).toBeNull(); expect(phoneProblem(raw)).toContain("10 цифр после +7"); });
  it("подсказки: Россия — с +7; два номера — «один номер в поле»", () => {
    expect(phoneProblem("+8 900 555 01 91")).toContain("начинается с +7");
    expect(phoneProblem("+7 900 555-01-91, +7 900 555-01-92")).toContain("один номер в поле");
    expect(phoneProblem("8 900 555 01 91 / 8 900 555 01 92")).toContain("один номер в поле");
  });
  it("пусто и «—» допустимы", () => { expect(canonicalPhone("")).toBe(""); expect(canonicalPhone(" — ")).toBe("—"); });
  it("normalizePhone не портит непонятное", () => expect(normalizePhone(" Самовывоз ")).toBe("Самовывоз"));
});

describe("трек", () => {
  it("пробелы убираются, латиница — заглавными", () => {
    expect(canonicalTrack(" 12 3456 789 ")).toBe("123456789");
    expect(canonicalTrack("rb 123456789 ru")).toBe("RB123456789RU");
  });
  it("«САМОВЫВОЗ» и «—» остаются", () => { expect(canonicalTrack("самовывоз")).toBe("САМОВЫВОЗ"); expect(canonicalTrack("—")).toBe("—"); });
  it.each(["AB#123456", "1".repeat(41), "12.34"])("%j — отказ", (raw) => {
    expect(canonicalTrack(raw)).toBeNull(); expect(trackProblem(raw)).toContain("не длиннее 40");
  });
  it("кириллица, похожая на латиницу, становится латиницей; прочая кириллица — отказ", () => {
    expect(canonicalTrack("RА123456789RU")).toBe("RA123456789RU");
    expect(canonicalTrack("ЖУК12345")).toBeNull(); expect(trackProblem("Привет")).toContain("латинские буквы");
  });
  it("короткий трек принимается с предупреждением", () => {
    expect(canonicalTrack("0000")).toBe("0000"); expect(trackWarning("0000")).toContain("6+ знаков"); expect(trackWarning("123456")).toBe("");
  });
  it("normalizeTrack: непонятное не трогает", () => expect(normalizeTrack("0000")).toBe("0000"));
});

it("трек из одной повторяющейся цифры — предупреждение, как короткий", () => {
  expect(trackWarning("000000")).toContain("Одни и те же цифры");
  expect(trackWarning("1111111111")).toContain("Одни и те же цифры");
  expect(trackWarning("0000")).toContain("6+ знаков");
  expect(trackWarning("120000")).toBe("");
  expect(trackWarning("AAAAAAA")).toBe("");
});
