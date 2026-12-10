import { fireEvent, screen, waitFor } from "@testing-library/react";

/* «База данных» (RD8): вкладки другой группы — в меню «Группа вкладок: … ▾». Тест берёт вкладку, где бы она ни была:
   кнопку в строке вкладок или пункт меню (меню открывается само). Число вкладки — в тексте элемента в обоих случаях. */

type Name = string | RegExp;

function menu() {
  return screen.queryByRole("menu", { name: "Вкладки базы данных" });
}

function inMenu(name: Name): HTMLElement | null {
  const open = menu();
  if (!open) return null;
  return Array.from(open.querySelectorAll<HTMLElement>("[role=menuitemradio]"))
    .find((item) => { const text = item.querySelector("span")?.textContent ?? ""; return typeof name === "string" ? text === name : name.test(text); }) ?? null;
}

/** Вкладка базы данных: кнопка в строке вкладок, иначе — пункт меню групп (меню открывается). */
export function dbTab(name: Name): HTMLElement {
  const direct = screen.queryAllByRole("button", { name }).find((button) => button.classList.contains("rf-tab"));
  if (direct) return direct;
  if (!menu()) fireEvent.click(screen.getByRole("button", { name: /^Группа вкладок/ }));
  const item = inMenu(name);
  if (!item) throw new Error(`Нет вкладки «${String(name)}» ни в строке, ни в меню групп`);
  return item;
}

/** То же, когда шапка ещё строится. */
export async function findDbTab(name: Name): Promise<HTMLElement> {
  let found: HTMLElement | null = null;
  await waitFor(() => { found = dbTab(name); });
  return found!;
}

/** Открыть вкладку базы данных. */
export function openDbTab(name: Name): void {
  fireEvent.click(dbTab(name));
}

/** Кнопка в окне «Колонки» списка («+ Столбец» — там по стандарту списка): окно открывается, если закрыто. */
export function inColumns(name: Name): HTMLElement {
  const opener = screen.getAllByRole("button", { name: "Колонки" })[0];
  if (opener.getAttribute("aria-expanded") !== "true") fireEvent.click(opener);
  return screen.getByRole("button", { name });
}

/** Пункт меню-кнопки («Excel ▾», «+ Запись ▾»): меню открывается, пункт нажимается. */
export function pickFromMenu(opener: Name, item: Name): void {
  fireEvent.click(screen.getAllByRole("button", { name: opener })[0]);
  fireEvent.click(screen.getByRole("menuitem", { name: item }));
}

/** «Excel ▾» → «Выгрузить в Excel…» (список как на экране). */
export function exportToExcel(): void {
  pickFromMenu(/^Excel/, /^Выгрузить в Excel/);
}
