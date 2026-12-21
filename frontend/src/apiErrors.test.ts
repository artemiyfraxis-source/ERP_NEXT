import { expect, it } from "vitest";
import { ApiError, shippingFailureText, validationText } from "./api";

/* Отказ проверки полей (422 Pydantic) — словами, не «HTTP 422» (владелец 04.12.2026, рабочее место ВАЦ). */
it("words a Pydantic 422 by field and type; the server's own «Value error» text is kept", () => {
  expect(validationText([{ loc: ["body", "target", "left"], type: "missing", msg: "Field required" }]))
    .toBe("Сервер не принял запрос: поле «target.left» — не заполнено");
  expect(validationText([{ loc: ["body", "fmax_ghz"], type: "greater_than", msg: "x", ctx: { gt: 0 } },
    { loc: ["body", "note"], type: "value_error", msg: "Value error, Номер уже занят" }]))
    .toBe("Сервер не принял запрос: поле «fmax_ghz» — должно быть больше 0; поле «note» — Номер уже занят");
  expect(validationText([{ loc: ["body"], type: "new_type", msg: "?" }])).toBe("Сервер не принял запрос: недопустимое значение");
  expect(validationText("строка")).toBe("");
  expect(validationText([])).toBe("");
});

it("the general parser keeps the field name as sent; shipping screens name it in Russian", () => {
  const item = { loc: ["body", "contact"], type: "string_too_long", msg: "x", ctx: { max_length: 255 } };
  expect(validationText([item])).toBe("Сервер не принял запрос: поле «contact» — не длиннее 255 знаков");
  expect(validationText([item], { contact: "Контакт" })).toContain("«Контакт»");
  const refusal = new ApiError("x", 422, [item]);
  expect(shippingFailureText(refusal, "не удалось")).toBe("Сервер не принял запрос: поле «Получатель» — не длиннее 255 знаков");
  expect(shippingFailureText(new ApiError("Отгрузка закрыта", 409), "не удалось")).toBe("Отгрузка закрыта");
});
