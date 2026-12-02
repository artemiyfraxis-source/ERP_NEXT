import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { openPrintHtml } from "./print";
import { QualityMethods, tableOfContents } from "./QualityMethods";

vi.mock("./print", async (importOriginal) => ({ ...(await importOriginal<typeof import("./print")>()), openPrintHtml: vi.fn() }));

afterEach(() => { vi.mocked(openPrintHtml).mockClear(); window.history.replaceState(null, "", "/"); });

it("shows СТО ФРАК-002 with a table of contents and switches to СТО ФРАК-001 with every defect section", async () => {
  render(<QualityMethods />);
  const sto2 = await screen.findByRole("region", { name: /СТО ФРАК-002-2026/ });
  const toc = await within(sto2).findByRole("navigation", { name: "Оглавление" });
  expect(within(toc).getByRole("link", { name: "Лист регистрации изменений" })).toBeInTheDocument();
  expect(within(sto2).getByRole("heading", { level: 2, name: "12. Выполнение измерений" })).toBeInTheDocument();

  fireEvent.click(screen.getByRole("tab", { name: /СТО ФРАК-001-2026/ }));
  const sto1 = await screen.findByRole("region", { name: /СТО ФРАК-001-2026/ });
  const toc1 = await within(sto1).findByRole("navigation", { name: "Оглавление" });
  for (const section of ["4.1 Резка", "4.3 Опрессовка (обжим) контактов и наконечников", "4.8 Коаксиальные разъёмы", "4.12 Подготовка жилы"]) {
    expect(within(toc1).getByRole("link", { name: section })).toBeInTheDocument();
  }
  expect(within(sto1).getByRole("heading", { level: 2, name: "3. Классы дефектов" })).toBeInTheDocument();
  expect(window.location.search).toContain("doc=sto-001");
});

it("prints the open document through the browser print dialog", async () => {
  const opened = vi.mocked(openPrintHtml);
  render(<QualityMethods />);
  const sto2 = await screen.findByRole("region", { name: /СТО ФРАК-002-2026/ });
  await within(sto2).findByRole("navigation", { name: "Оглавление" });
  fireEvent.click(within(sto2).getByRole("button", { name: "Печать / PDF" }));
  expect(opened).toHaveBeenCalledTimes(1);
  const html = opened.mock.calls[0][0];
  expect(html).toContain("<title>СТО ФРАК-002-2026 Методика измерений КСВН и вносимых потерь</title>");
  expect(html).toContain("Лист регистрации изменений");
  expect(html).not.toContain("Оглавление");
});

it("builds the table of contents from level 2 and 3 headings", () => {
  expect(tableOfContents("# Т\n\n## 1. Раздел\n\nтекст\n\n### 1.1 **Пункт**\n\n#### глубже")).toEqual([
    { block: 1, level: 2, title: "1. Раздел" }, { block: 3, level: 3, title: "1.1 Пункт" },
  ]);
});
