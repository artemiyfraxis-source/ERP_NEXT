import { describe, expect, it } from "vitest";
import { LEGACY_BORDER, benchBorderState, latestVerdict, legacyBorderState, verdictBig } from "./vswrLegacyBorder";

// Ревью #1260: одна запись — одни слова на всех экранах; слова — по состоянию серии старого «на границе» (до 04.12.2026).
describe("vswrLegacyBorder", () => {
  it("words every state the same on every screen (the ОТК lane uses the same long form, #1256)", () => {
    expect(LEGACY_BORDER).toEqual({
      open: { word: "нужен новый замер", long: "старый замер «на границе» (до 04.12.2026) — нужен новый замер", tone: "warn" },
      awaiting_controller: { word: "ждёт решения контролёра",
        long: "старый замер «на границе» (до 04.12.2026), перемер тоже на границе — ждёт решения контролёра", tone: "warn" },
      closed: { word: "на границе (до 04.12.2026)", long: "старый замер «на границе» (до 04.12.2026)", tone: "neutral" },
    });
  });

  it.each([
    [{ verdict: "border", repeat_of: null }, true, "open"],
    [{ verdict: "border" }, true, "open"],
    [{ verdict: "border", repeat_of: "m1" }, true, "awaiting_controller"],
    [{ verdict: "border", repeat_of: null }, false, "closed"],
    [{ verdict: "border", repeat_of: "m1" }, false, "closed"],
    [{ verdict: "pass", repeat_of: "m1" }, true, null],
    [{ verdict: "fail" }, true, null],
    [{ verdict: "held" }, true, null],
  ])("series state of %o (latest %s) → %s", (row, latest, expected) => {
    expect(legacyBorderState(row, latest)).toBe(expected);
  });

  it.each([
    [{ code: "border", final: false }, "open"],
    [{ code: "border", final: true, decision_needed: true }, "awaiting_controller"],
    [{ code: "border", final: false, decision_needed: true }, "awaiting_controller"],
    [{ code: "border", final: true }, "closed"],
    [{ code: "pass", final: true }, null],
  ])("bench item %o → %s", (verdict, expected) => {
    expect(benchBorderState(verdict)).toBe(expected);
  });

  it.each([
    [{ verdict: "border", repeat_of: null }, "Нужен новый замер", "warning"],
    [{ verdict: "border", repeat_of: "m1" }, "Ждёт решения контролёра", "warning"],
    [{ verdict: "pass" }, "Годен", "success"],
    [{ verdict: "pass", awaits_confirmation: true }, "Ждёт подтверждения контролёра", "warning"],
    [{ verdict: "held" }, "Ждёт подтверждения контролёра", "warning"],
    [{ verdict: "fail" }, "Не годен", "danger"],
    [{ verdict: "unknown" }, "Измерено", "neutral"],
  ])("latest record %o → «%s» (%s)", (latest, word, tone) => {
    expect(latestVerdict(latest)).toEqual({ word, tone });
  });

  it.each([
    [{ code: "border", final: false }, false, "НУЖЕН НОВЫЙ ЗАМЕР", "warn"],
    [{ code: "border", final: true, decision_needed: true }, false, "ЖДЁТ РЕШЕНИЯ КОНТРОЛЁРА", "warn"],
    [{ code: "border", final: true }, false, "НА ГРАНИЦЕ (ДО 04.12.2026)", "neutral"],
    // СИ: окончательный старый «на границе» лежит в пределах нормы ± U — «ГОДЕН», как в карточке СИ (#1198).
    [{ code: "border", final: true }, true, "ГОДЕН", "ok"],
    [{ code: "border", final: false }, true, "НУЖЕН НОВЫЙ ЗАМЕР", "warn"],
    [{ code: "pass", final: true }, false, "ГОДЕН", "ok"],
    [{ code: "fail", final: true }, false, "НЕ ГОДЕН", "danger"],
    [{ code: "not_assessed", final: true }, false, "НЕ ОЦЕНИВАЕТСЯ", "neutral"],
  ])("big word of %o (instrument %s) → %s", (verdict, instrument, word, tone) => {
    expect(verdictBig(verdict, instrument)).toEqual({ word, tone });
  });
});
