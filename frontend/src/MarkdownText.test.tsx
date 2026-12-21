import { expect, it } from "vitest";
import { render } from "@testing-library/react";
import { codeFirst, MarkdownText } from "./MarkdownText";

it("marks only tables whose first column is a code", () => {
  const { container } = render(<MarkdownText text={"| Код | Дефект |\n|---|---|\n| Д-1 | х |\n\n| Наименование | № |\n|---|---|\n| а | б |"} />);
  const tables = container.querySelectorAll("table");
  expect(tables[0]).toHaveClass("vna-method-table-code");
  expect(tables[1]).not.toHaveClass("vna-method-table-code");
  expect(codeFirst([])).toBe(false);
});
