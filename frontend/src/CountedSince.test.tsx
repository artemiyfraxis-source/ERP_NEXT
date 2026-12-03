import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { CountedSince } from "./CountedSince";

it("names the day the statistics start from", () => {
  render(<CountedSince since="2026-12-04" />);
  expect(screen.getByText("Учёт с 04.12.2026 — пробный период не учитывается")).toBeInTheDocument();
});

it("shows nothing until the server names the day", () => {
  const { container } = render(<CountedSince />);
  expect(container).toBeEmptyDOMElement();
});
