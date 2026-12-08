import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { FulfillmentErrorText } from "./fulfillmentErrorText";

afterEach(() => { cleanup(); window.history.replaceState({}, "", "/"); });

it("ГРН заблокированной партии — ссылка на склад с фильтром, без перезагрузки", () => {
  const popstate = vi.fn();
  window.addEventListener("popstate", popstate);
  render(<div role="alert"><FulfillmentErrorText text="Партия GRN-0042 заблокирована: требуется решение ОТК" /></div>);
  const link = screen.getByRole("link", { name: "GRN-0042" });
  expect(link.getAttribute("href")).toBe("?section=stock&q=GRN-0042");
  expect(link.getAttribute("title")).toBe("Открыть партию на складе");
  expect(screen.getByRole("alert").textContent).toBe("Партия GRN-0042 заблокирована: требуется решение ОТК");
  fireEvent.click(link);
  expect(window.location.search).toBe("?section=stock&q=GRN-0042");
  expect(popstate).toHaveBeenCalledTimes(1);
  window.removeEventListener("popstate", popstate);
});

it("другое сообщение остаётся обычным текстом", () => {
  render(<div role="alert"><FulfillmentErrorText text="Не удалось выдать" /></div>);
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByRole("alert").textContent).toBe("Не удалось выдать");
});
