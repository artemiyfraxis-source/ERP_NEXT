import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { kitsetsApi, type KitsetComponent, type KitsetLot, type WarehouseLot } from "./api";
import { FolderDialog } from "./ProjectCardView";
import { LotPicker } from "./ProjectSpecTab";
import { ProjectWindow } from "./ProjectWindow";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const lot = (grn: string, name: string) => ({
  id: grn, lot_id: grn, version: 1, warehouse: "ЦАР", grn, package: "", article: "XHP-4", name, unit: "шт", storage_location: "A1", available: "10", reserved: "",
}) as unknown as WarehouseLot;
const component = (patch: Partial<KitsetComponent> = {}): KitsetComponent => ({
  art: "XHP-4", type: "Разъём", name: "Колодка четырёхконтактная", link: "", per: "1", scrap: "0", batch: "1", unit: "шт", lot: null, ...patch,
});
const bound: KitsetLot = { lot_id: "ГРН-1", warehouse: "ЦАР", grn: "ГРН-1", package: "" };
const open = (props: Partial<Parameters<typeof LotPicker>[0]> = {}) => render(<LotPicker project="591К.3" component={component()} batch={1}
  current={null} close={vi.fn()} pick={vi.fn(async () => "")} {...props} />);

describe("LotPicker — поиск и «Снять привязку»", () => {
  it("ищет сначала по артикулу, а при пустом ответе один раз по названию и говорит об этом", async () => {
    const lots = vi.spyOn(kitsetsApi, "lots").mockImplementation(async (query: string) => ({ lots: query === "XHP-4" ? [] : [lot("ГРН-7", "Колодка четырёхконтактная")] }));
    open();
    expect(screen.getByLabelText("Поиск по складу")).toHaveValue("XHP-4");
    expect(await screen.findByText("ГРН-7")).toBeInTheDocument();
    expect(screen.getByText("по артикулу XHP-4 не найдено — показано по названию")).toBeInTheDocument();
    expect(lots.mock.calls.map(([query]) => query)).toEqual(["XHP-4", "Колодка четырёхконтактная"]);
  });

  it("находит по артикулу без второго запроса и без пометки", async () => {
    const lots = vi.spyOn(kitsetsApi, "lots").mockResolvedValue({ lots: [lot("ГРН-8", "Другое имя")] });
    open();
    expect(await screen.findByText("ГРН-8")).toBeInTheDocument();
    expect(screen.queryByText(/показано по названию/)).toBeNull();
    expect(lots).toHaveBeenCalledTimes(1);
  });

  it("без артикула ищет по названию", () => {
    vi.spyOn(kitsetsApi, "lots").mockResolvedValue({ lots: [] });
    open({ component: component({ art: "" }) });
    expect(screen.getByLabelText("Поиск по складу")).toHaveValue("Колодка четырёхконтактная");
  });

  it("«Снять привязку» сначала спрашивает; «Вернуться» ничего не снимает, подтверждение — снимает", async () => {
    vi.spyOn(kitsetsApi, "lots").mockResolvedValue({ lots: [] });
    const pick = vi.fn(async (_lot: KitsetLot | null) => "");
    open({ component: component({ lot: bound }), current: bound, pick });
    fireEvent.click(screen.getByRole("button", { name: "Снять привязку" }));
    expect(screen.getByText("ГРН перестанет быть зарезервирован под позицию.")).toBeInTheDocument();
    expect(pick).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
    expect(pick).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Снять привязку" }));
    fireEvent.click(screen.getByRole("button", { name: "Снять привязку" }));
    await waitFor(() => expect(pick).toHaveBeenCalledWith(null));
  });
});

describe("FolderDialog и общий каркас окна", () => {
  const setFolder = () => vi.spyOn(kitsetsApi, "setFolder").mockResolvedValue({ card: {} } as Awaited<ReturnType<typeof kitsetsApi.setFolder>>);

  it("Esc и × с набранной ссылкой спрашивают; второй Esc не закрывает; «Вернуться к правке» возвращает", () => {
    const close = vi.fn();
    render(<FolderDialog project="591К.3" current="" onSaved={vi.fn()} onClose={close} />);
    fireEvent.change(screen.getByLabelText("Ссылка на папку"), { target: { value: "https://disk.example/a" } });
    fireEvent.keyDown(screen.getByLabelText("Ссылка на папку"), { key: "Escape" });
    expect(screen.getByText("Закрыть без сохранения? Введённое пропадёт.")).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole("button", { name: "Вернуться к правке" }), { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правке" }));
    expect(screen.queryByText(/Закрыть без сохранения\?/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("Esc с фокусом на странице (body) тоже спрашивает при вводе", () => {
    const close = vi.fn();
    render(<FolderDialog project="591К.3" current="https://a.example" onSaved={vi.fn()} onClose={close} />);
    fireEvent.change(screen.getByLabelText("Ссылка на папку"), { target: { value: "https://b.example" } });
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.getByText(/Закрыть без сохранения\?/)).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
  });

  it("«Убрать ссылку»: «Вернуться» оставляет ссылку, подтверждение зовёт setFolder(project, \"\")", async () => {
    const save = setFolder();
    const onSaved = vi.fn();
    render(<FolderDialog project="591К.3" current="https://a.example" onSaved={onSaved} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Убрать ссылку" }));
    expect(screen.getByText(/Ссылка на папку уйдёт из карточки проекта/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Убрать ссылку" }));
    fireEvent.click(screen.getByRole("button", { name: "Убрать ссылку" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("591К.3", ""));
    expect(onSaved).toHaveBeenCalled();
  });

  it("Enter в поле при открытом подтверждении ничего не сохраняет", () => {
    const save = setFolder();
    render(<FolderDialog project="591К.3" current="https://a.example" onSaved={vi.fn()} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ссылка на папку"), { target: { value: "https://new.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Убрать ссылку" }));
    fireEvent.submit(screen.getByLabelText("Ссылка на папку").closest("form")!);
    expect(save).not.toHaveBeenCalled();
  });

  it("после успешного сохранения окно уходит без вопроса", async () => {
    const save = setFolder();
    const onSaved = vi.fn();
    render(<FolderDialog project="591К.3" current="" onSaved={onSaved} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Ссылка на папку"), { target: { value: "https://disk.example/a" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить ссылку" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(save).toHaveBeenCalledWith("591К.3", "https://disk.example/a");
    expect(screen.queryByText(/Закрыть без сохранения\?/)).toBeNull();
  });

  it("ProjectWindow: после сохранения (ввод снят, кнопка погасла, фокус на странице) Esc закрывает сразу", () => {
    const close = vi.fn();
    const view = (dirty: boolean) => <ProjectWindow title="Окно" label="Окно" dirty={dirty} close={close} onSubmit={vi.fn()} primary={{ label: "Сохранить", disabled: !dirty }}><input aria-label="поле" /></ProjectWindow>;
    const { rerender } = render(view(true));
    rerender(view(false));
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });
});
