import { expect, it } from "vitest";
import { shortOrgName } from "./orgName";

it("сокращает форму собственности только в начале названия, без учёта регистра", () => {
  expect(shortOrgName("Общество с ограниченной ответственностью «Радиоком»")).toBe("ООО «Радиоком»");
  expect(shortOrgName("ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ Ромашка")).toBe("ООО Ромашка");
  expect(shortOrgName("Акционерное общество «Приборы»")).toBe("АО «Приборы»");
  expect(shortOrgName("Публичное акционерное общество «Банк»")).toBe("ПАО «Банк»");
  expect(shortOrgName("Закрытое акционерное общество «Завод»")).toBe("ЗАО «Завод»");
  expect(shortOrgName("Открытое акционерное общество «Станкозавод»")).toBe("ОАО «Станкозавод»");
  expect(shortOrgName("Общество с ограниченной ответственностью«Вега»")).toBe("ООО«Вега»");
  expect(shortOrgName("Акционерное общество„Север“")).toBe("АО„Север“");
  expect(shortOrgName("Индивидуальный предприниматель Иванов И. И.")).toBe("ИП Иванов И. И.");
});
it("не трогает форму в середине, готовые сокращения, пустое и null", () => {
  expect(shortOrgName("Завод (Акционерное общество)")).toBe("Завод (Акционерное общество)");
  expect(shortOrgName("Обществознание")).toBe("Обществознание");
  expect(shortOrgName("ООО «Стойка-Про»")).toBe("ООО «Стойка-Про»");
  expect(shortOrgName(null)).toBe("");
  expect(shortOrgName("  ")).toBe("");
});
