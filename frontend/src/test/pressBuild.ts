import { fireEvent, screen } from "@testing-library/react";

/** Сборка в генераторе (RD9): «Проверить ЭТК» → шаг «Проверка» → «Выпустить ЭТК» (черновик) / «Выпустить ревизию N»
 *  (выданная). Предупреждения (распиновка, состав вне операций) выпуск не держат; блокирующее — кнопка недоступна.
 *  `name` — для старых вызовов («Создать» / «Пересобрать»): выбирает ту же главную кнопку шага. */
export function pressBuild(_name: "Создать" | "Пересобрать" = "Создать") {
  if (!screen.queryByRole("button", { name: "Проверить ЭТК" }) && screen.queryByRole("button", { name: "← Исходные данные" })) backToInput();
  toCheck();
  pressIssue();
}

/** Список шага «Проверка». */
export function checkList() {
  return screen.getByRole("region", { name: "Проверка перед выпуском" });
}

/** «Проверить ЭТК»: шаг «Проверка». */
export function toCheck() {
  fireEvent.click(screen.getByRole("button", { name: "Проверить ЭТК" }));
}

/** «← Исходные данные»: снова форма. */
export function backToInput() {
  fireEvent.click(screen.getByRole("button", { name: "← Исходные данные" }));
}

/** Главная кнопка шага «Проверка». Непринятые предупреждения открывают окно с одной причиной — она вводится
 *  (`reason`) и выпуск идёт «Выпустить с N предупреждениями». */
export function pressIssue(reason = "Проверено технологом") {
  fireEvent.click(screen.getByRole("button", { name: /^(Выпустить ЭТК|Выпустить ревизию \d+)$/ }));
  const confirm = screen.queryByRole("button", { name: /^Выпустить с \d+ предупреждени/ });
  if (!confirm) return;
  fireEvent.change(screen.getByPlaceholderText("Почему так можно"), { target: { value: reason } });
  fireEvent.click(screen.getByRole("button", { name: /^Выпустить с \d+ предупреждени/ }));
}

/** Бывший вопрос «Состав КБ не вошёл в операции»: теперь строка «Проверки», выпуск не держит. */
export function createWithoutContacts() { /* строка «Проверки» — ничего нажимать не нужно */ }
