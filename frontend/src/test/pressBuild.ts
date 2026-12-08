import { fireEvent, screen, within } from "@testing-library/react";

/** «Создать» / «Пересобрать» генератора: если распиновка не проверена (pinoutCheck.ts), в вопросе — «Создать всё равно»;
 *  если контакты или провода состава не вошли в операции (у теста нет карт опрессовки), — «Создать без них». */
export function pressBuild(name: "Создать" | "Пересобрать" = "Создать") {
  fireEvent.click(screen.getByRole("button", { name }));
  const ask = screen.queryByRole("dialog", { name: "Распиновка не проверена" });
  if (ask) fireEvent.click(within(ask).getByRole("button", { name: "Создать всё равно" }));
  createWithoutContacts();
}

/** Вопрос «Состав КБ не вошёл в операции» — «Создать без них». */
export function createWithoutContacts() {
  const contacts = screen.queryByRole("dialog", { name: "Состав КБ не вошёл в операции" });
  if (contacts) fireEvent.click(within(contacts).getByRole("button", { name: "Создать без них" }));
}
