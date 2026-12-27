import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { customersApi } from "./customersApi";
import type { ItemAddressee, Principal } from "./api";
import { ProjectFactsStrip } from "./ProjectFactsStrip";
import type { ProjectNow } from "./projectsApi";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const principal = { user: { id: "u1", name: "Т" }, roles: [], access_level: "user", permissions: {} } as unknown as Principal;
const now = { project: "708К.9", deadline: "2026-12-10", work_days_left: -4, burning: true, next_step: "", next_place: "", ordered: "100", made: "10", shipped: "0", kit_eta: "2026-12-24" } as unknown as ProjectNow;
const item = (effective: Record<string, string>) => ({ project: "708К.9", item_index: "КБ1", name: "Жгут", version: 1, overrides: {}, effective } as unknown as ItemAddressee);
const full = { carrier: "СДЭК", shipping_point: "г. Москва, ул. 6-я Радиальная, д. 17", contact: "Иванова М.", phone: "+7 903 111-22-33", terms: "ДОСТАВКА" };

it("delivery is one «Доставка» cell: short text, full data in the tooltip, the window on click", () => {
  const edit = vi.fn();
  render(<ProjectFactsStrip project="708К.9" now={now} customer="ООО" delivery={[item(full)]} principal={principal} editDelivery={edit} />);
  for (const label of ["Перевозчик", "Адрес", "Получатель", "Телефон"]) expect(screen.queryByText(label)).toBeNull();
  const cell = screen.getByRole("button", { name: "СДЭК · г. Москва, ул. 6-я Радиальная, д. 17" });
  expect(cell).toHaveAttribute("title", "Перевозчик: СДЭК\nАдрес: г. Москва, ул. 6-я Радиальная, д. 17\nПолучатель: Иванова М.\nТелефон: +7 903 111-22-33");
  fireEvent.click(cell);
  expect(edit).toHaveBeenCalled();
});

it("empty delivery says «не задана»; pickup says «Самовывоз»; КБ that differ say so", () => {
  const { unmount } = render(<ProjectFactsStrip project="708К.9" now={now} customer="" delivery={[item({})]} principal={principal} />);
  expect(screen.getByText("не задана")).toBeInTheDocument();
  unmount();
  const pickup = render(<ProjectFactsStrip project="708К.9" now={now} customer="" delivery={[item({ terms: "САМОВЫВОЗ" })]} principal={principal} />);
  expect(screen.getByText("Самовывоз")).toBeInTheDocument();
  pickup.unmount();
  render(<ProjectFactsStrip project="708К.9" now={now} customer="" delivery={[item(full), item({ ...full, carrier: "ПЭК" })]} principal={principal} />);
  expect(screen.getByText("разная по КБ")).toBeInTheDocument();
});

it("only a recipient or a phone — the cell still says something", () => {
  render(<ProjectFactsStrip project="708К.9" now={now} customer="" delivery={[item({ contact: "Петров П." })]} principal={principal} editDelivery={vi.fn()} />);
  expect(screen.getByRole("button", { name: "только получатель" })).toHaveAttribute("title", expect.stringContaining("Петров П."));
});

const seller = { ...principal, permissions: { shipping: "view" } } as unknown as Principal;
const owner = (id: string) => ({ customer: { id, name: "ООО «Пример»" }, name: "", reason: null }) as never;
const strip = (project: string, who = seller, more: Partial<ProjectNow> = {}) =>
  <ProjectFactsStrip project={project} now={{ ...now, ...more }} customer="ООО «Пример»" delivery={null} principal={who} />;

it("«Заказчик» opens his card in the directory; no card or no right — plain text (MISS-customers-3)", async () => {
  const find = vi.spyOn(customersApi, "ofProject").mockResolvedValue(owner("c7"));
  const { unmount } = render(strip("708К.9"));
  fireEvent.click(await screen.findByRole("button", { name: "ООО «Пример»" }));
  expect(window.location.search).toBe("?section=customers&customer=c7");
  unmount(); find.mockClear();
  render(strip("708К.9", principal));
  expect(screen.queryByRole("button", { name: "ООО «Пример»" })).toBeNull();
  expect(find).not.toHaveBeenCalled();
  cleanup();
  for (const answer of [null, { customer: null, name: "ООО «Пример»", reason: "нет в справочнике" }]) {
    find.mockResolvedValue(answer as never);
    render(strip("708К.9"));
    await waitFor(() => expect(find).toHaveBeenCalled());
    expect(screen.getByText("ООО «Пример»").tagName).toBe("SPAN");
    cleanup(); find.mockClear();
  }
});

it("a late customer of the previous project never becomes the link of this one", async () => {
  let late = (_: never) => undefined as void;
  vi.spyOn(customersApi, "ofProject").mockImplementation((project) => project === "708К.9" ? new Promise((resolve) => { late = resolve as never; }) : Promise.reject(new Error("нет связи")));
  const { rerender } = render(strip("708К.9"));
  rerender(strip("708К.10"));
  await act(async () => { late(owner("чужой")); });
  expect(screen.queryByRole("button", { name: "ООО «Пример»" })).toBeNull();
});

it("«Отгружено» warns what went above the run; an older server sends no such number", () => {
  const { unmount } = render(strip("708К.9", principal, { made: "100", shipped: "100", over_shipped: "230" }));
  expect(screen.getByTitle("Сверх тиража уехало 230 шт")).toHaveTextContent("+230");
  unmount();
  render(strip("708К.9", principal, { made: "100", shipped: "100" }));
  expect(screen.queryByText(/^\+/)).toBeNull();
});
