import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { openPrintHtml } from "./print";
import { METHOD_DOCS, QualityMethods, pdfFileName, tableOfContents } from "./QualityMethods";

vi.mock("./print", async (importOriginal) => ({ ...(await importOriginal<typeof import("./print")>()), openPrintHtml: vi.fn() }));

afterEach(() => { vi.mocked(openPrintHtml).mockClear(); window.history.replaceState(null, "", "/"); });

it("shows СТО ФРАК-002 with a table of contents and switches to СТО ФРАК-001 with every defect section", async () => {
  render(<QualityMethods />);
  const sto2 = await screen.findByRole("region", { name: /СТО ФРАК-002-2026/ });
  const toc = await within(sto2).findByRole("navigation", { name: "Оглавление" });
  expect(within(toc).getByRole("link", { name: "Лист регистрации изменений" })).toBeInTheDocument();
  expect(within(sto2).getByRole("heading", { level: 2, name: /^12\.? Выполнение измерений$/ })).toBeInTheDocument();

  fireEvent.click(screen.getByRole("tab", { name: /СТО ФРАК-001-2026/ }));
  const sto1 = await screen.findByRole("region", { name: /СТО ФРАК-001-2026/ });
  const toc1 = await within(sto1).findByRole("navigation", { name: "Оглавление" });
  for (const section of ["4.1 Резка", "4.3 Опрессовка (обжим) контактов и наконечников", "4.8 Коаксиальные разъёмы — исключён, см. СТО ФРАК-003-2026, подразделы 5.6, 5.8", "4.12 Подготовка жилы"]) {
    expect(within(toc1).getByRole("link", { name: section })).toBeInTheDocument();
  }
  expect(within(sto1).getByRole("heading", { level: 2, name: /^4\.? Типовые дефекты, признаки отбраковки и методы контроля$/ })).toBeInTheDocument();
  expect(window.location.search).toContain("doc=sto-001");
});

it("opens СТО ФРАК-003 for coaxial assemblies by tab and by the address", async () => {
  expect(METHOD_DOCS.map((item) => item.id)).toEqual(["sto-002", "sto-001", "sto-003"]);
  const { unmount } = render(<QualityMethods />);
  fireEvent.click(screen.getByRole("tab", { name: /СТО ФРАК-003-2026/ }));
  const sto3 = await screen.findByRole("region", { name: /СТО ФРАК-003-2026/ });
  const toc = await within(sto3).findByRole("navigation", { name: "Оглавление" });
  for (const section of ["5.1 Резка коаксиального кабеля", "5.8 Электрические параметры"]) expect(within(toc).getByRole("link", { name: new RegExp(`^${section}`) })).toBeInTheDocument();
  expect(window.location.search).toContain("doc=sto-003");
  expect(pdfFileName(METHOD_DOCS[2], "Редакция 1 от 03.12.2026")).toBe("СТО ФРАК-003-2026 ред. 1.pdf");
  unmount();
  window.history.replaceState(null, "", "/?section=quality&tab=methods&doc=sto-003");
  render(<QualityMethods />);
  expect(await screen.findByRole("region", { name: /СТО ФРАК-003-2026/ })).toBeInTheDocument();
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

it("offers the issued PDF of the open document with the edition in the file name", async () => {
  render(<QualityMethods />);
  const sto2 = await screen.findByRole("region", { name: /СТО ФРАК-002-2026/ });
  await within(sto2).findByRole("navigation", { name: "Оглавление" });
  const link = within(sto2).getByRole("link", { name: "Скачать PDF" });
  expect(link.getAttribute("href")).toMatch(/sto-frak-002-2026.*\.pdf/);
  expect(link.getAttribute("download")).toMatch(/^СТО ФРАК-002-2026 ред\. \d+\.pdf$/);

  fireEvent.click(screen.getByRole("tab", { name: /СТО ФРАК-001-2026/ }));
  const sto1 = await screen.findByRole("region", { name: /СТО ФРАК-001-2026/ });
  await within(sto1).findByRole("navigation", { name: "Оглавление" });
  expect(within(sto1).getByRole("link", { name: "Скачать PDF" }).getAttribute("href")).toMatch(/sto-frak-001-2026.*\.pdf/);
});

it("names the PDF by the edition line of the text", () => {
  const doc = METHOD_DOCS.find((item) => item.id === "sto-001")!;
  expect(pdfFileName(doc, "# СТО ФРАК-001-2026\n\nРедакция 4 от 03.12.2026.\n")).toBe("СТО ФРАК-001-2026 ред. 4.pdf");
  expect(pdfFileName(doc, null)).toBe("СТО ФРАК-001-2026.pdf");
});

it("builds the table of contents from level 2 and 3 headings", () => {
  expect(tableOfContents("# Т\n\n## 1. Раздел\n\nтекст\n\n### 1.1 **Пункт**\n\n#### глубже")).toEqual([
    { block: 1, level: 2, title: "1. Раздел" }, { block: 3, level: 3, title: "1.1 Пункт" },
  ]);
});
