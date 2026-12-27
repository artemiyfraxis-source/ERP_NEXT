import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { kitsetsApi, type KitsetComponent, type KitsetIssueAssembly, type KitsetLot, type KitsetStockLot } from "./api";
import { FolderDialog } from "./ProjectCardView";
import { IssueKitWindow, LotPicker } from "./ProjectSpecTab";
import { ProjectWindow } from "./ProjectWindow";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const lot = (grn: string, name: string): KitsetStockLot => ({
  lot_id: grn, version: 1, warehouse: "ЦАР", grn, package: "", article: "XHP-4", name, unit: "шт", storage_location: "A1", available: "10", reserved: "",
});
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

  it("курсор сразу в поле ссылки (PRJ-16)", () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(pointer: fine)", addEventListener() {}, removeEventListener() {} }));
    render(<FolderDialog project="591К.3" current="" onSaved={vi.fn()} onClose={vi.fn()} />);
    expect(document.activeElement).toBe(screen.getByLabelText("Ссылка на папку"));
    vi.unstubAllGlobals();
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

describe("IssueKitWindow — выбор КБ для отправки (прод 663К.3, 09.12.2026)", () => {
  const kb = (index: string, patch: Partial<KitsetIssueAssembly> = {}): KitsetIssueAssembly => ({
    index, name: "Жгут", run: "2", has_items: true, request: null, ...patch,
  });
  const sentKb = (index: string, no: string) => kb(index, { request: { id: `r-${index}`, no, status: "Новая" } });
  const openWindow = (assemblies: KitsetIssueAssembly[], done = vi.fn()) => {
    vi.spyOn(kitsetsApi, "issueState").mockResolvedValue({ project: "663К.3", assemblies });
    render(<IssueKitWindow project="663К.3" deadline="2099-10-20" close={vi.fn()} done={done} />);
  };
  const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

  it("ничего не отмечает молча: КБ без заявки со своим флажком, кнопка выключена с причиной", async () => {
    openWindow([sentKb("КБ1", "REQ.26.0000001"), kb("КБ2"), kb("КБ3")]);
    const first = await screen.findByLabelText("Отправить КБ2");
    expect((first as HTMLInputElement).checked).toBe(false);
    expect((screen.getByLabelText("Отправить КБ3") as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByLabelText("Отправить КБ1")).toBeNull();
    expect(screen.getByText("уже отправлена: REQ.26.0000001 · Новая")).toBeInTheDocument();
    expect(button("Отправить").disabled).toBe(true);
    expect(screen.getByText("отметьте КБ")).toBeInTheDocument();
  });

  it("кнопка называет отправляемое; снятая отметка выключает её; уходят только отмеченные", async () => {
    const issue = vi.spyOn(kitsetsApi, "issue").mockResolvedValue({ created: [{ no: "REQ.26.0000009", index: "КБ3", shortfall: [] }], skipped: [], message: "Заявок создано: 1." });
    const done = vi.fn();
    openWindow([sentKb("КБ1", "REQ.26.0000001"), kb("КБ2"), kb("КБ3")], done);
    fireEvent.click(await screen.findByLabelText("Отправить КБ3"));
    expect(button("Отправить: КБ3").disabled).toBe(false);
    fireEvent.click(screen.getByLabelText("Отправить КБ2"));
    expect(button("Отправить: КБ2, КБ3")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Отправить КБ2"));
    fireEvent.click(button("Отправить: КБ3"));
    await waitFor(() => expect(issue).toHaveBeenCalledWith("663К.3", "2099-10-20", ["КБ3"]));
    await waitFor(() => expect(done).toHaveBeenCalledWith("Заявок создано: 1. КБ3 — REQ.26.0000009", ""));
  });

  it("единственная отправляемая КБ отмечена сама; КБ без состава не отправить", async () => {
    openWindow([sentKb("КБ1", "REQ.26.0000001"), kb("КБ4", { has_items: false }), kb("КБ5")]);
    expect(((await screen.findByLabelText("Отправить КБ5")) as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByLabelText("Отправить КБ4")).toBeNull();
    expect(screen.getByText("нет состава — отправить нельзя")).toBeInTheDocument();
    expect(button("Отправить: КБ5").disabled).toBe(false);
  });

  it("без списка КБ отправить нечего: кнопка выключена, причина названа", async () => {
    vi.spyOn(kitsetsApi, "issueState").mockRejectedValue(new Error("offline"));
    render(<IssueKitWindow project="663К.3" deadline={null} close={vi.fn()} done={vi.fn()} />);
    expect(await screen.findByText(/Нет списка КБ проекта/)).toBeInTheDocument();
    expect(button("Отправить").disabled).toBe(true);
  });

  it("КБ, где набирать нечего, без флажка и с причиной", async () => {
    const reason = "набирать нечего: все позиции — давальческие или расходник маркиратора";
    openWindow([kb("КБ1"), kb("КБ2", { nothing_to_pick: reason })]);
    expect(((await screen.findByLabelText("Отправить КБ1")) as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByLabelText("Отправить КБ2")).toBeNull();
    expect(screen.getByText(reason)).toBeInTheDocument();
  });

  it("отказ посреди отправки показан целиком и список КБ перечитан", async () => {
    const stopped = "Созданы: REQ.26.0000001 (КБ1). Не отправлена КБ2: снята с заказа.";
    vi.spyOn(kitsetsApi, "issue").mockRejectedValue(new Error(stopped));
    const state = vi.spyOn(kitsetsApi, "issueState")
      .mockResolvedValueOnce({ project: "663К.3", assemblies: [kb("КБ1"), kb("КБ2")] })
      .mockResolvedValue({ project: "663К.3", assemblies: [sentKb("КБ1", "REQ.26.0000001")] });
    render(<IssueKitWindow project="663К.3" deadline="2099-10-20" close={vi.fn()} done={vi.fn()} />);
    fireEvent.click(await screen.findByLabelText("Отправить КБ1"));
    fireEvent.click(screen.getByLabelText("Отправить КБ2"));
    fireEvent.click(button("Отправить: КБ1, КБ2"));
    expect(await screen.findByText(stopped)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("уже отправлена: REQ.26.0000001 · Новая")).toBeInTheDocument());
    expect(state).toHaveBeenCalledTimes(2);
  });

  it("отказ без перечитанных изменений (нет дедлайна, сеть) не сбрасывает отметки; уходит только то, что ещё можно", async () => {
    vi.spyOn(kitsetsApi, "issue").mockRejectedValue(new Error("нет связи"));
    vi.spyOn(kitsetsApi, "issueState")
      .mockResolvedValueOnce({ project: "663К.3", assemblies: [kb("КБ1"), kb("КБ2"), kb("КБ3")] })
      .mockResolvedValue({ project: "663К.3", assemblies: [sentKb("КБ1", "REQ.26.0000001"), kb("КБ2"), kb("КБ3")] });
    render(<IssueKitWindow project="663К.3" deadline="2099-10-20" close={vi.fn()} done={vi.fn()} />);
    fireEvent.click(await screen.findByLabelText("Отправить КБ1"));
    fireEvent.click(screen.getByLabelText("Отправить КБ2"));
    fireEvent.click(button("Отправить: КБ1, КБ2"));
    expect(await screen.findByText("нет связи")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByLabelText("Отправить КБ1")).toBeNull());
    expect((screen.getByLabelText("Отправить КБ2") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Отправить КБ3") as HTMLInputElement).checked).toBe(false);
    expect(button("Отправить: КБ2")).toBeTruthy();
  });
});

describe("IssueKitWindow — много КБ и закрытый проект (обход 26.12.2026)", () => {
  const kbs = (count: number): KitsetIssueAssembly[] => Array.from({ length: count }, (_, i) => ({
    index: `КБ${i + 1}`, name: "Жгут", run: "10", has_items: true, request: i === 0 ? { id: "r", no: "REQ-1", status: "Новая" } : null }));
  const serve = (count: number, closed?: string) => vi.spyOn(kitsetsApi, "issueState").mockResolvedValue(
    { project: "802К.1", assemblies: kbs(count), ...(closed === undefined ? {} : { closed }) } as Awaited<ReturnType<typeof kitsetsApi.issueState>>);

  it("«Все неотправленные» отмечает и снимает разом, в кнопке — сколько; «не отправлена» янтарём, как в «Где сейчас»", async () => {
    serve(14, "");
    const issue = vi.spyOn(kitsetsApi, "issue").mockResolvedValue({ created: [], message: "Готово.", skipped: [] } as unknown as Awaited<ReturnType<typeof kitsetsApi.issue>>);
    render(<IssueKitWindow project="802К.1" deadline="2099-10-20" close={vi.fn()} done={vi.fn()} />);
    const all = await screen.findByLabelText("Все неотправленные: 13 КБ") as HTMLInputElement;
    expect(screen.getAllByText("не отправлена")[0]).toHaveClass("tone-warn");
    fireEvent.click(screen.getByLabelText("Отправить КБ3"));
    expect(all.indeterminate).toBe(true);
    fireEvent.click(all);
    fireEvent.click(all);
    expect(screen.getByRole("button", { name: "Отправить" })).toBeDisabled();
    fireEvent.click(all);
    fireEvent.click(screen.getByRole("button", { name: "Отправить: 13 КБ" }));
    await waitFor(() => expect(issue).toHaveBeenCalledTimes(1));
    expect(issue.mock.calls[0][2]).toHaveLength(13);
  });

  it("закрытый проект: предупреждает и переспрашивает, «Вернуться» ничего не шлёт", async () => {
    serve(2, "Отменён");
    const issue = vi.spyOn(kitsetsApi, "issue").mockResolvedValue({ created: [], message: "Готово.", skipped: [] } as unknown as Awaited<ReturnType<typeof kitsetsApi.issue>>);
    render(<IssueKitWindow project="802К.1" deadline="2099-10-20" close={vi.fn()} done={vi.fn()} />);
    expect(await screen.findByText(/Проект «Отменён»: заявка всё равно встанет/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ2" }));
    fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
    expect(issue).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Отправить: КБ2" }));
    fireEvent.click(screen.getByRole("button", { name: "Отправить всё равно" }));
    await waitFor(() => expect(issue).toHaveBeenCalledTimes(1));
  });

  it("прежний ответ сервера без `closed`: отправка без вопроса", async () => {
    serve(2);
    const issue = vi.spyOn(kitsetsApi, "issue").mockResolvedValue({ created: [], message: "Готово.", skipped: [] } as unknown as Awaited<ReturnType<typeof kitsetsApi.issue>>);
    render(<IssueKitWindow project="802К.1" deadline="2099-10-20" close={vi.fn()} done={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Отправить: КБ2" }));
    await waitFor(() => expect(issue).toHaveBeenCalledTimes(1));
  });
});
