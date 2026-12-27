import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, DELIVERY_FIELDS, shippingApi, type ItemAddressee } from "./api";
import { ItemDeliveryWindow, ProjectDataWindow } from "./ProjectData";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const item = (item_index: string, version = 0): ItemAddressee => ({
  project: "591К.3", item_index, version, name: "Жгут", overrides: {},
  effective: { receiver: "Получатель", shipping_point: "Москва", phone: "123", contact: "Иванов", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" },
  provenance: Object.fromEntries(DELIVERY_FIELDS.map((key) => [key, "project"])) as ItemAddressee["provenance"], updated_by: "", updated_at: null,
});

it("deduplicates receipt rows and explicitly clears only the edited field", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressee").mockResolvedValue({ project: "591К.3", items: [] });
  const close = vi.fn();
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1", 2), item("КБ1", 2)]} onSaved={vi.fn()} close={close} />);
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(save).toHaveBeenCalledWith("591К.3", { item_index: "КБ1", version: 2, fields: { phone: "" } });
});

it("shows effective values with no inheritance controls and saves only the changed recipient", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressee").mockResolvedValue({ project: "591К.3", items: [] });
  const project = vi.spyOn(shippingApi, "saveAddressee");
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1", 3)]} onSaved={vi.fn()} close={vi.fn()} />);
  expect(screen.queryByText(/Как у проекта|Задано для КБ|Не менять/)).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/Применить:/)).not.toBeInTheDocument();
  expect(screen.getByLabelText("Организация")).toHaveValue("Получатель");
  expect(screen.getByLabelText("Получатель")).toHaveValue("Иванов");
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", { item_index: "КБ1", version: 3, fields: { contact: "Петров" } }));
  expect(project).not.toHaveBeenCalled();
});

it("bulk saves explicit overrides and keeps drafts after an atomic version conflict", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressees")
    .mockRejectedValueOnce(new ApiError("Доставка КБ2 изменилась", 409))
    .mockResolvedValue({ project: "591К.3", items: [] });
  vi.spyOn(shippingApi, "itemAddressees").mockResolvedValue({ project: "591К.3", items: [item("КБ1", 4), { ...item("КБ2", 8), effective: { ...item("КБ2").effective, phone: "+7 900 999-00-00" } }] });
  const close = vi.fn();
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1", 4), item("КБ2", 7)]} onSaved={vi.fn()} close={close} />);
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+7 900 456-00-00" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await screen.findByText("Доставка КБ2 изменилась");
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Телефон")).toHaveValue("+7 900 456-00-00");
  fireEvent.click(screen.getByRole("button", { name: "Обновить данные" }));
  await screen.findByText(/Телефон: 123; \+7 900 999-00-00/);
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(save).toHaveBeenLastCalledWith("591К.3", [
    { item_index: "КБ1", version: 4, fields: { phone: "+7 900 456-00-00" } },
    { item_index: "КБ2", version: 8, fields: { phone: "+7 900 456-00-00" } },
  ]);
});

it("shows mixed addresses and saves only an edited phone to every selected KB", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressees").mockResolvedValue({ project: "591К.3", items: [] });
  const second = { ...item("КБ2", 5), effective: { ...item("КБ2").effective, shipping_point: "Тула" } };
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1", 2), second]} onSaved={vi.fn()} close={vi.fn()} />);
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue("");
  expect(screen.getByLabelText("Адрес доставки")).toHaveAttribute("placeholder", "разные");
  expect(screen.getByLabelText("Телефон")).toHaveValue("123");
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+7 900 456-00-00" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", [
    { item_index: "КБ1", version: 2, fields: { phone: "+7 900 456-00-00" } },
    { item_index: "КБ2", version: 5, fields: { phone: "+7 900 456-00-00" } },
  ]));
});

it("disables saving again when an edit is reverted to the effective value", () => {
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1")]} onSaved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Иванов" } });
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
});

it("refreshes a reverted edit after conflict without overwriting another employee's value", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressee")
    .mockRejectedValueOnce(new ApiError("Доставка изменилась", 409))
    .mockResolvedValue({ project: "591К.3", items: [] });
  vi.spyOn(shippingApi, "itemAddressees").mockResolvedValue({ project: "591К.3", items: [
    { ...item("КБ1", 3), effective: { ...item("КБ1").effective, phone: "+7 900 999-00-00" } },
  ] });
  const close = vi.fn();
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1", 2)]} onSaved={vi.fn()} close={close} />);
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+7 900 456-00-00" } });
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "123" } });
  fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await screen.findByText("Доставка изменилась");
  expect(save).toHaveBeenLastCalledWith("591К.3", { item_index: "КБ1", version: 2, fields: { contact: "Петров" } });
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Обновить данные" }));
  await waitFor(() => expect(screen.getByLabelText("Телефон")).toHaveValue("+7 900 999-00-00"));
  expect(screen.getByLabelText("Получатель")).toHaveValue("Петров");
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(save).toHaveBeenLastCalledWith("591К.3", { item_index: "КБ1", version: 3, fields: { contact: "Петров" } });
});

it("телефон-мусор отклоняется под полем, а сохранённый старый номер не трогается", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressee").mockResolvedValue({ project: "591К.3", items: [] });
  render(<ItemDeliveryWindow project="591К.3" items={[item("КБ1", 2)]} onSaved={vi.fn()} close={vi.fn()} />);
  expect(screen.getByLabelText("Телефон")).toHaveValue("123");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "Самовывоз" } });
  expect(screen.getByText(/10 цифр после \+7/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить доставку" }));
  expect(await screen.findByText(/Не сохранено: исправьте 1 поле/)).toBeInTheDocument();
  expect(save).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "8 (900) 555 01 91" } });
  fireEvent.blur(screen.getByLabelText("Телефон"));
  expect(screen.getByLabelText("Телефон")).toHaveValue("+7 900 555-01-91");
});

it("keeps the project card open and shows the server warning when a pickup answer says carrier and address are not stored", async () => {
  const save = vi.spyOn(shippingApi, "saveAddressee").mockResolvedValue({ addressee: { project: "591К.3", version: 2 } as never, warnings: ["Самовывоз: перевозчик и адрес не сохраняются"] });
  const close = vi.fn(); const saved = vi.fn();
  render(<ProjectDataWindow project="591К.3" customer="З" stored={undefined} canManage close={close} onSaved={saved} />);
  fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+7 900 000-00-00" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  expect(await screen.findByText("Сохранено")).toHaveClass("success-banner");
  expect(screen.getByText("Самовывоз: перевозчик и адрес не сохраняются").closest(".warning-inline")).toBeInTheDocument();
  expect(save).toHaveBeenCalled(); expect(saved).toHaveBeenCalled(); expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Закрыть" })).toBeInTheDocument();
});

/* Доставка КБ и самовывоз (обход 26.12.2026, INT-01 и INT-26). */
const FULL = { receiver: "ООО", shipping_point: "г. Пермь, ул. Лишняя, 5", phone: "", contact: "", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" } as ItemAddressee["effective"];
const kb = (item_index: string, over: Partial<ItemAddressee> & { project_values?: Partial<ItemAddressee["effective"]> } = {}): ItemAddressee => ({ ...item(item_index, 1), effective: FULL, ...over });
const saveOne = () => vi.spyOn(shippingApi, "saveItemAddressee").mockResolvedValue({ project: "591К.3", items: [] });
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

it("КБ под самовывозом проекта: набранный и спрятанный обратно адрес не уходит, «Самовывоз» перевозчиком — тоже", async () => {
  const save = saveOne();
  render(<ItemDeliveryWindow project="591К.3" items={[kb("КБ1", { effective: { ...FULL, terms: "САМОВЫВОЗ", shipping_point: "", carrier: "" } })]} onSaved={vi.fn()} close={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "ДОСТАВКА ТК" } });
  fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "г. Пермь, ул. Лишняя, 5" } });
  fireEvent.change(screen.getByLabelText("Перевозчик"), { target: { value: "СДЭК" } });
  fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "САМОВЫВОЗ" } });
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();  // менять нечего
  fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
  press("Сохранить доставку");
  await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", { item_index: "КБ1", version: 1, fields: { contact: "Петров" } }));
});

it("уходя с самовывоза, показывает адрес проекта — он и возьмётся, поэтому своим не становится", async () => {
  const save = saveOne();
  render(<ItemDeliveryWindow project="591К.3" onSaved={vi.fn()} close={vi.fn()} items={[kb("КБ1", { overrides: { terms: "САМОВЫВОЗ" }, effective: { ...FULL, terms: "САМОВЫВОЗ", shipping_point: "", carrier: "" },
    project_values: { ...FULL, shipping_point: "г. Омск, ул. Верная, 1" } })]} />);
  fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "ДОСТАВКА ТК" } });
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue("г. Омск, ул. Верная, 1");
  expect(screen.getByLabelText("Перевозчик")).toHaveValue("СДЭК");
  press("Сохранить доставку");
  await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", { item_index: "КБ1", version: 1, fields: { terms: "ДОСТАВКА ТК" } }));
});

it("своё поле КБ помечено и возвращается «как в проекте»; передумать можно до сохранения", async () => {
  const save = saveOne();
  render(<ItemDeliveryWindow project="591К.3" onSaved={vi.fn()} close={vi.fn()} items={[kb("КБ1", { overrides: { shipping_point: FULL.shipping_point }, project_values: { ...FULL, shipping_point: "г. Омск, ул. Верная, 1" } })]} />);
  expect(screen.getAllByText("своё у КБ")).toHaveLength(1);
  press("Адрес доставки: как в проекте");
  expect(screen.getByLabelText("Адрес доставки")).toHaveTextContent("г. Омск, ул. Верная, 1");
  press("Адрес доставки: оставить своё");
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue(FULL.shipping_point);
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
  press("Адрес доставки: как в проекте");
  press("Сохранить доставку");
  await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", { item_index: "КБ1", version: 1, fields: {}, inherit: ["shipping_point"] }));
});

it("у нескольких КБ названо, у каких своё; получатель и телефон возвращаются вместе", async () => {
  const save = vi.spyOn(shippingApi, "saveItemAddressees").mockResolvedValue({ project: "591К.3", items: [] });
  const own = { contact: "Петров", phone: "+7 900 000-00-01" };
  render(<ItemDeliveryWindow project="591К.3" onSaved={vi.fn()} close={vi.fn()} items={[kb("КБ1"), kb("КБ2", { overrides: own, effective: { ...FULL, ...own } })]} />);
  expect(screen.getAllByText("своё у КБ2")).toHaveLength(2);
  press("Телефон: как в проекте");
  expect(screen.getAllByText("возьмётся из карточки проекта")).toHaveLength(2);  // прежний сервер значений проекта не присылает
  press("Сохранить доставку");
  await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", ["КБ1", "КБ2"].map((item_index) => ({ item_index, version: 1, fields: {}, inherit: ["contact", "phone"] }))));
});

it("старый ответ без `overrides` и `project_values` — обычные поля без отметок", () => {
  const { overrides: _gone, ...old } = kb("КБ1");
  render(<ItemDeliveryWindow project="591К.3" items={[old as ItemAddressee]} onSaved={vi.fn()} close={vi.fn()} />);
  expect(screen.queryByText(/своё у/)).toBeNull();
  expect(screen.getByLabelText("Адрес доставки")).toHaveValue(FULL.shipping_point);
});

it("слова сервера о КБ: окно остаётся с тем, что сохранено", async () => {
  const stored = kb("КБ1", { version: 2, effective: { ...FULL, terms: "САМОВЫВОЗ", shipping_point: "", carrier: "", contact: "Петров" } });
  vi.spyOn(shippingApi, "saveItemAddressee").mockResolvedValue({ project: "591К.3", items: [stored, kb("КБ9")], warnings: ["Самовывоз: перевозчик и адрес не сохраняются"] } as never);
  const close = vi.fn();
  render(<ItemDeliveryWindow project="591К.3" items={[kb("КБ1")]} onSaved={vi.fn()} close={close} />);
  fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "Клин" } });
  press("Сохранить доставку");
  expect(await screen.findByText("Самовывоз: перевозчик и адрес не сохраняются")).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Способ доставки")).toHaveValue("САМОВЫВОЗ");
  expect(screen.getByLabelText("Получатель")).toHaveValue("Петров");
  expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
});

it("данные проекта: самовывоз не шлёт адреса и перевозчика, до сохранения предупреждает о КБ, Esc с набранным спрашивает", async () => {
  vi.spyOn(shippingApi, "itemAddressees").mockResolvedValue({ project: "591К.3", items: [kb("КБ1", { overrides: { shipping_point: "Пермь", carrier: "ПЭК" } })] });
  const save = vi.spyOn(shippingApi, "saveAddressee").mockResolvedValue({ addressee: { project: "591К.3", version: 2, terms: "САМОВЫВОЗ" } as never });
  const close = vi.fn();
  const open = (terms: string | null, carrier: string) => render(<ProjectDataWindow project="591К.3" customer="З" canManage close={close} onSaved={vi.fn()}
    stored={{ project: "591К.3", version: 1, ...FULL, terms, carrier } as never} />);
  open(null, "Самовывоз");  // старая запись без условия сама по себе — не «набранное»
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  expect(close).toHaveBeenCalledTimes(1);
  cleanup();
  open("ДОСТАВКА ТК", "СДЭК");
  expect(screen.getByRole("heading", { name: "Данные доставки проекта · 591К.3" })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "Клин" } });
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  expect(close).toHaveBeenCalledTimes(1);
  press("Остаться");
  fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "САМОВЫВОЗ" } });
  expect(await screen.findByText("У КБ1 свои адрес и перевозчик — при самовывозе они будут убраны")).toBeInTheDocument();
  press("Сохранить");
  await waitFor(() => expect(save).toHaveBeenCalledWith({ project: "591К.3", version: 1, terms: "САМОВЫВОЗ" }));
});

it("старая карточка (условий нет, перевозчик «Самовывоз»): правка комментария не шлёт условия и не спрашивает о КБ", async () => {
  const items = vi.spyOn(shippingApi, "itemAddressees");
  const save = vi.spyOn(shippingApi, "saveAddressee").mockResolvedValue({ addressee: { project: "591К.3", version: 2 } as never });
  render(<ProjectDataWindow project="591К.3" customer="З" canManage close={vi.fn()} onSaved={vi.fn()} stored={{ project: "591К.3", version: 1, ...FULL, terms: null, carrier: "Самовывоз", shipping_point: "" } as never} />);
  expect(screen.getByLabelText("Способ доставки")).toHaveValue("САМОВЫВОЗ");
  fireEvent.change(screen.getByLabelText("Комментарий для склада"), { target: { value: "до обеда" } });
  press("Сохранить");
  await waitFor(() => expect(save).toHaveBeenCalledWith({ project: "591К.3", version: 1, note: "до обеда" }));
  expect(items).not.toHaveBeenCalled();
});

it("старая карточка: способ доставки тронули — условие уходит, даже если выбрали то же «Самовывоз»; о КБ не спрашивает", async () => {
  const items = vi.spyOn(shippingApi, "itemAddressees");
  const save = vi.spyOn(shippingApi, "saveAddressee").mockResolvedValue({ addressee: { project: "591К.3", version: 2, terms: "САМОВЫВОЗ" } as never });
  render(<ProjectDataWindow project="591К.3" customer="З" canManage close={vi.fn()} onSaved={vi.fn()} stored={{ project: "591К.3", version: 1, ...FULL, terms: null, carrier: "Самовывоз", shipping_point: "" } as never} />);
  for (const value of ["ДОСТАВКА ТК", "САМОВЫВОЗ"]) fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value } });
  press("Сохранить");
  await waitFor(() => expect(save).toHaveBeenCalledWith({ project: "591К.3", version: 1, terms: "САМОВЫВОЗ" }));
  expect(items).not.toHaveBeenCalled();  // карточка и была самовывозом: у КБ сервер ничего не снимает
});
