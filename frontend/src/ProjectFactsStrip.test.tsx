import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ItemAddressee, Principal } from "./api";
import { ProjectFactsStrip } from "./ProjectFactsStrip";
import type { ProjectNow } from "./projectsApi";

afterEach(cleanup);

const principal = { user: { id: "u1", name: "Т" }, roles: [], access_level: "user", permissions: {} } as unknown as Principal;
const now = { project: "708К.9", deadline: "2026-12-10", work_days_left: -4, burning: true, next_step: "", next_place: "", ordered: "100", made: "10", shipped: "0", kit_eta: "2026-12-24" } as unknown as ProjectNow;
const item = (effective: Record<string, string>) => ({ project: "708К.9", item_index: "КБ1", name: "Жгут", version: 1, overrides: {}, effective } as unknown as ItemAddressee);
const full = { carrier: "СДЭК", shipping_point: "г. Москва, ул. 6-я Радиальная, д. 17", contact: "Иванова М.", phone: "+7 903 111-22-33", terms: "ДОСТАВКА" };

it("delivery is one «Доставка» cell: short text, full data in the tooltip, the window on click", () => {
  const edit = vi.fn();
  render(<ProjectFactsStrip now={now} customer="ООО" delivery={[item(full)]} principal={principal} editDelivery={edit} />);
  for (const label of ["Перевозчик", "Адрес", "Получатель", "Телефон"]) expect(screen.queryByText(label)).toBeNull();
  const cell = screen.getByRole("button", { name: "СДЭК · г. Москва, ул. 6-я Радиальная, д. 17" });
  expect(cell).toHaveAttribute("title", "Перевозчик: СДЭК\nАдрес: г. Москва, ул. 6-я Радиальная, д. 17\nПолучатель: Иванова М.\nТелефон: +7 903 111-22-33");
  fireEvent.click(cell);
  expect(edit).toHaveBeenCalled();
});

it("empty delivery says «не задана»; pickup says «Самовывоз»; КБ that differ say so", () => {
  const { unmount } = render(<ProjectFactsStrip now={now} customer="" delivery={[item({})]} principal={principal} />);
  expect(screen.getByText("не задана")).toBeInTheDocument();
  unmount();
  const pickup = render(<ProjectFactsStrip now={now} customer="" delivery={[item({ terms: "САМОВЫВОЗ" })]} principal={principal} />);
  expect(screen.getByText("Самовывоз")).toBeInTheDocument();
  pickup.unmount();
  render(<ProjectFactsStrip now={now} customer="" delivery={[item(full), item({ ...full, carrier: "ПЭК" })]} principal={principal} />);
  expect(screen.getByText("разная по КБ")).toBeInTheDocument();
});

it("only a recipient or a phone — the cell still says something", () => {
  render(<ProjectFactsStrip now={now} customer="" delivery={[item({ contact: "Петров П." })]} principal={principal} editDelivery={vi.fn()} />);
  expect(screen.getByRole("button", { name: "только получатель" })).toHaveAttribute("title", expect.stringContaining("Петров П."));
});
