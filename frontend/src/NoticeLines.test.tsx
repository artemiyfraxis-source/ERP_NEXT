import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { NoticeLines } from "./NoticeLines";

const items = (box: HTMLElement) => [...box.querySelectorAll("li")].map((item) => item.textContent);

it("одно замечание — текст, несколько — список в том же порядке", () => {
  const one = render(<NoticeLines text="КБ1: тираж 10 → 25 по расчёту." />).container;
  expect(one.innerHTML).toBe("КБ1: тираж 10 → 25 по расчёту.");
  expect(items(render(<NoticeLines text={"второе\nпервое\n\nвторое"} />).container)).toEqual(["второе", "первое", "второе"]);
});

it("итог стоит над списком; без замечаний списка нет", () => {
  const { container } = render(<NoticeLines lead text={"Проект «808К.1»: сборок 1\nрезерв ГРН: партия занята"} />);
  expect(container.firstChild?.textContent).toBe("Проект «808К.1»: сборок 1");
  expect(items(container)).toEqual(["резерв ГРН: партия занята"]);
  expect(render(<NoticeLines lead text="Проект «808К.1»: сборок 1" />).container.innerHTML).toBe("Проект «808К.1»: сборок 1");
});
