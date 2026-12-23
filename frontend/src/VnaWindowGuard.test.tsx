import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AnalyserCard } from "./AnalyserCard";
import { chosenVnaWindow, keepVnaWindow } from "./vnaWindowChoice";

/* Часть приложения со старым окном не загрузилась (нет связи, на сервере уже новая сборка): во второе окно пускают всё равно. */
vi.mock("./vnaClassic/VnaClassic", () => { throw new TypeError("Failed to fetch dynamically imported module"); });
vi.mock("./VnaBench", () => ({ VnaBench: ({ onClassic }: { onClassic: () => void }) => <div><p>новое окно открыто</p><button type="button" onClick={onClassic}>Старое окно</button></div>, ArinstBench: () => null }));
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("the chunk of the old window does not load: the message leads into the new one, the choice is dropped, and the next try loads anew", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const close = vi.fn();
  keepVnaWindow("classic");
  render(<AnalyserCard row={null} benchNumber="ВО.902" canQuality close={close} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Старое окно стенда не открылось из-за ошибки. Сеанс на сервере не закрыт — продолжайте во втором окне и сообщите в техотдел.");
  expect(chosenVnaWindow()).toBe("new");   // и после «Обновить страницу» откроется новое
  expect(screen.getByRole("button", { name: "Обновить страницу" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  expect(close).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  expect(await screen.findByText("новое окно открыто")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Старое окно" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Старое окно стенда не открылось"));
  fireEvent.click(screen.getByRole("button", { name: "Новое окно" }));
  expect(await screen.findByText("новое окно открыто")).toBeInTheDocument();
});
