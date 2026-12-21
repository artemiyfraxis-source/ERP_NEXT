import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ProjectStatus, type ProjectStatusApi } from "./ProjectStatus";

const preview = {
  project: "709К.1", value: "В работе", kb: "", direction: "forward" as const, reason_required: false, error: "", message: "",
  terminal: "", blocker: "", warnings: [], kbs: [], preview_token: "tok-1",
};

it("writes through the given adapter for a project without a card and reports no card back", async () => {
  const api: ProjectStatusApi = {
    stagePreview: vi.fn(async () => preview),
    setStatus: vi.fn(async () => null),
  };
  const onChanged = vi.fn();
  render(<ProjectStatus project="709К.1" status="Новый" blocker="" canEdit api={api} onChanged={onChanged} />);

  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  const menu = screen.getByRole("menu", { name: "Статус проекта 709К.1" });
  fireEvent.click(within(menu).getByRole("menuitem", { name: "СТОП" }));
  fireEvent.change(screen.getByLabelText("Причина СТОП"), { target: { value: "нет разъёмов" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить" }));
  await waitFor(() => expect(api.setStatus).toHaveBeenCalledWith("709К.1", { action: "block", value: "СТОП", text: "нет разъёмов" }));
  expect(onChanged).toHaveBeenCalledWith(null);

  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitemradio", { name: "В работе" }));
  await waitFor(() => expect(api.stagePreview).toHaveBeenCalledWith("709К.1", "В работе"));
  fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
  await waitFor(() => expect(api.setStatus).toHaveBeenCalledWith("709К.1", { action: "status", value: "В работе", reason: "", preview_token: "tok-1" }));
});

it("shows plain chips without the menu when editing is not allowed", () => {
  render(<ProjectStatus project="709К.1" status="В работе" blocker="СТОП" canEdit={false} onChanged={vi.fn()} />);
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.getByText("СТОП")).toBeInTheDocument();
});

it("offers the stages it is given, in that order, instead of its own list", () => {
  const stages = ["Новый", "ОТК", "Принято складом", "Упаковано", "Отгружено"];
  render(<ProjectStatus project="709К.1" status="ОТК" blocker="" canEdit stages={stages} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  const items = within(screen.getByRole("menu")).getAllByRole("menuitemradio").map((item) => item.textContent?.trim());
  expect(items.filter((name) => stages.includes(name ?? ""))).toEqual(stages);
  expect(items).not.toContain("КБ на складе");
});

it("falls back to the short ladder, blockers СТОП / ОЖИД ИНФ / ОЖИД КОМПЛ and a marks block", () => {
  render(<ProjectStatus project="709К.1" status="Новый" blocker="" canEdit tcReady kitPicked={false} onChanged={vi.fn()} />);
  expect(screen.getByText("ТК готова")).toBeInTheDocument();
  expect(screen.getByText("КБ не набрана")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  const menu = screen.getByRole("menu");
  expect(within(menu).getAllByRole("menuitemradio").map((item) => item.textContent?.trim()).filter((name) => !/^(да|нет|авто)$/.test(name ?? "")))
    .toEqual(["Новый", "В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано", "Отгружено", "Отменён"]);
  expect(within(menu).getAllByRole("menuitem").map((item) => item.textContent?.trim())).toEqual(["Авто", "СТОП", "ОЖИД ИНФ", "ОЖИД КОМПЛ"]);
  expect(within(menu).getByText("Отметки")).toBeInTheDocument();
});

it("picks «Готово» by hand from any stage — backwards from «ОТК» too — through the stage window", async () => {
  // Владелец 29.10: «не могу руками теперь поставить Готово»; «Готово» — производство закончено, перед «ОТК».
  const api: ProjectStatusApi = { stagePreview: vi.fn(async () => ({ ...preview, value: "Готово" })), setStatus: vi.fn(async () => null) };
  const onChanged = vi.fn();
  render(<ProjectStatus project="709К.1" status="ОТК" blocker="" canEdit api={api} onChanged={onChanged} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  const ready = within(screen.getByRole("menu")).getByRole("menuitemradio", { name: "Готово" });
  expect(ready).toHaveAttribute("data-tone", "success");
  expect(within(screen.getByRole("menu")).getByRole("menuitemradio", { name: "ОТК пройден" })).toHaveAttribute("data-tone", "success");
  fireEvent.click(ready);
  await waitFor(() => expect(api.stagePreview).toHaveBeenCalledWith("709К.1", "Готово"));
  fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
  await waitFor(() => expect(api.setStatus).toHaveBeenCalledWith("709К.1", { action: "status", value: "Готово", reason: "", preview_token: "tok-1" }));
  expect(onChanged).toHaveBeenCalledWith(null);
});

it("sets a mark by hand and returns it to auto through the adapter", async () => {
  const api: ProjectStatusApi = { stagePreview: vi.fn(async () => preview), setStatus: vi.fn(async () => null) };
  render(<ProjectStatus project="709К.1" status="Новый" blocker="" canEdit tcReady={false} tcManual="нет" api={api} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  fireEvent.click(screen.getByRole("menuitemradio", { name: "ТК: авто" }));
  await waitFor(() => expect(api.setStatus).toHaveBeenCalledWith("709К.1", { action: "marker", field: "tc_ready", value: "авто" }));
});

it("«Отменён» opens a confirmation with a mandatory reason and writes it, never in one click (PRJ-11, F3)", async () => {
  const api: ProjectStatusApi = { stagePreview: vi.fn(async () => preview), setStatus: vi.fn(async () => null) };
  const onChanged = vi.fn();
  render(<ProjectStatus project="713К.4" status="Новый" blocker="" canEdit api={api} onChanged={onChanged} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 713К.4/ }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitemradio", { name: "Отменён" }));

  const dialog = screen.getByRole("dialog", { name: "Отменить проект 713К.4" });
  expect(api.setStatus).not.toHaveBeenCalled();
  expect(screen.queryByRole("menu")).toBeNull();
  fireEvent.change(within(dialog).getByLabelText("Причина отмены проекта"), { target: { value: "заказчик отказался" } });
  fireEvent.click(within(dialog).getByRole("button", { name: /^Отменить проект / }));
  await waitFor(() => expect(api.setStatus).toHaveBeenCalledWith("713К.4", { action: "status", value: "Отменён", text: "заказчик отказался" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(onChanged).toHaveBeenCalledWith(null);
});

it("without the right to close projects: no «Закрыть проект», and a cancelled project is only a chip", () => {
  const { unmount } = render(<ProjectStatus project="713К.4" status="Новый" blocker="" canEdit canClose={false} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 713К.4/ }));
  expect(screen.queryByText("Закрыть проект")).toBeNull();
  expect(screen.queryByRole("menuitemradio", { name: "Отменён" })).toBeNull();
  unmount();
  render(<ProjectStatus project="713К.4" status="Отменён" blocker="" canEdit canClose={false} onChanged={vi.fn()} />);
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.getByText("Отменён")).toBeInTheDocument();
});

it("a cancelled project cannot be cancelled again; «Вернуть в работу» opens the stage window (F1)", async () => {
  const api: ProjectStatusApi = { stagePreview: vi.fn(async () => ({ ...preview, direction: "none" as const, terminal: "Отменён" })), setStatus: vi.fn(async () => null) };
  render(<ProjectStatus project="621К.2" status="Отменён" blocker="" canEdit api={api} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 621К.2/ }));
  expect(within(screen.getByRole("menu")).getByRole("menuitemradio", { name: "Отменён" })).toBeDisabled();
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Вернуть в работу" }));
  fireEvent.click(await screen.findByRole("button", { name: "Вернуть в работу" }));
  await waitFor(() => expect(api.setStatus).toHaveBeenCalledWith("621К.2", { action: "status", value: "авто", reason: "", preview_token: "tok-1" }));
});

it("a click on the marks or the blocker reaches the tile; the status button, menu and windows do not (F-16)", () => {
  const tile = vi.fn();
  render(<div onClick={tile}><ProjectStatus project="713К.4" status="Новый" blocker="СТОП" canEdit tcReady={false} kitPicked={false} onChanged={vi.fn()} /></div>);
  fireEvent.click(screen.getByText("КБ не набрана"));
  fireEvent.click(screen.getAllByText("СТОП").at(-1)!);
  expect(tile).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 713К.4/ }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitemradio", { name: "Отменён" }));
  fireEvent.click(screen.getByLabelText("Причина отмены проекта"));
  expect(tile).toHaveBeenCalledTimes(2);
});

it("opening the stage menu focuses the first item and arrows, Home and End walk the items (PRJ-25)", () => {
  render(<ProjectStatus project="709К.1" status="Новый" blocker="" canEdit onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 709К.1/ }));
  const menu = screen.getByRole("menu", { name: "Статус проекта 709К.1" });
  const items = Array.from(menu.querySelectorAll<HTMLButtonElement>("[role^=menuitem]")).filter((item) => !item.disabled);
  expect(document.activeElement).toBe(items[0]);
  fireEvent.keyDown(items[0], { key: "ArrowDown" });
  expect(document.activeElement).toBe(items[1]);
  fireEvent.keyDown(items[1], { key: "ArrowUp" });
  fireEvent.keyDown(items[0], { key: "ArrowUp" });
  expect(document.activeElement).toBe(items[items.length - 1]);
  fireEvent.keyDown(items[items.length - 1], { key: "Home" });
  expect(document.activeElement).toBe(items[0]);
  fireEvent.keyDown(items[0], { key: "End" });
  expect(document.activeElement).toBe(items[items.length - 1]);
});

it("writes the menu marker through the plan journal as a mark event, with no kitset call (PP-04)", async () => {
  const { productionPlanApi, kitsetsApi } = await import("./api");
  const { planStatusApi } = await import("./ProjectStatus");
  const add = vi.spyOn(productionPlanApi, "addEvent").mockResolvedValue({ event: {} } as never);
  const kit = vi.spyOn(kitsetsApi, "setMarker");
  const onChanged = vi.fn();
  render(<ProjectStatus project="614К.1" status="В работе" blocker="" canEdit api={planStatusApi} onChanged={onChanged} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 614К.1/ }));
  fireEvent.click(screen.getByRole("menuitemradio", { name: "КБ: да" }));
  await waitFor(() => expect(add).toHaveBeenCalledWith({ project: "614К.1", kind: "mark", blocker: "", text: "", deadline: null, field: "kit_picked", value: "да" }));
  expect(kit).not.toHaveBeenCalled();
  expect(onChanged).toHaveBeenCalledWith(null);
});

it("two clicks on a marker in the same tick write once", async () => {
  const run = vi.fn(() => new Promise<null>(() => {}));
  render(<ProjectStatus project="614К.1" status="В работе" blocker="" canEdit api={{ stagePreview: vi.fn(), setStatus: run }} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Статус проекта 614К.1/ }));
  const item = screen.getByRole("menuitemradio", { name: "ТК: да" });
  fireEvent.click(item);
  fireEvent.click(item);
  expect(run).toHaveBeenCalledTimes(1);
});
