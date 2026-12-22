// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { KitTable } from "./FulfillmentKitTable";
import type { FulfillmentFound, FulfillmentLine, FulfillmentRequest } from "./api";

/* Меню «⋯» строки набора (снимок владельца 22.12.2026): открытое меню — поверх закреплённых ячеек и вне рамки прокрутки. */

const line = (id: string): FulfillmentLine => ({
  id, requirement_id: id, article: id, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null,
});
const request: FulfillmentRequest = {
  id: "r1", number: "REQ.26.0000001", version: 1, created_at: "2026-12-01T10:00:00+03:00", requester: "Мастер", purpose: "П · КБ1",
  project: "П", deadline: null, status: "Новая", kind: "main", handout_location: null, return_location: null, fully_reserved: false,
  lines: [line("a"), line("b")],
};
const found: FulfillmentFound = {
  project: "П", positions: [], counts: { found: 0, similar: 0, absent: 2, picked: 0, total: 2 },
  items: ["a", "b"].map((id) => ({
    key: id, article: id, name: `Деталь ${id}`, unit: "шт", need: "4", taken: "0", waiting: "4", take: "0", group: "absent" as const, note: "", match: "",
    kbs: [{ request_id: "r1", kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "0" }], lots: [], line_ids: [id], picked_ids: [],
  })),
};
const table = () => render(<KitTable project="П" requests={[request]} found={found} lots={[]} busy={false} canEdit run={() => {}} />);
const trigger = (id: string) => screen.getByRole("button", { name: `Ещё действия: Деталь ${id}` });
const marked = () => [...document.querySelectorAll("td[data-menu-open]")].map((td) => td.closest("tr")!.getAttribute("data-kit-item"));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("the cell with the open menu is raised; Escape lowers it and returns focus to «⋯»", async () => {
  table();
  expect(marked()).toEqual([]);
  fireEvent.click(trigger("a"));
  await waitFor(() => expect(marked()).toEqual(["a"]));
  expect(document.activeElement).toHaveAttribute("role", "menuitem");
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() => expect(marked()).toEqual([]));
  expect(document.activeElement).toBe(trigger("a"));
  const css = readFileSync("src/fulfillmentBoard.css", "utf-8");
  expect(css).toMatch(/\.kit-grid td\.kit-act\[data-menu-open\] \{ z-index: 4; \}/);
  expect(css).toMatch(/\.kit-grid \.board-menu-list \{ position: fixed;/);
});

it("opens downward from «⋯», and upward when the window ends below it", async () => {
  let y = 100;
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const top = this.classList.contains("board-menu-btn") ? y : 0;
    return { top, bottom: this.classList.contains("board-menu-btn") ? y + 24 : 0, left: 0, right: 900, width: 0, height: 0, x: 0, y: top, toJSON: () => "" };
  });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(120);
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(220);
  table();
  fireEvent.click(trigger("a"));
  await waitFor(() => expect(screen.getByRole("menu").style.top).toBe("128px"));
  expect(screen.getByRole("menu").style.left).toBe("680px");
  y = window.innerHeight - 40;
  fireEvent.scroll(window);
  expect(screen.getByRole("menu").style.top).toBe(`${y - 4 - 120}px`);
});
