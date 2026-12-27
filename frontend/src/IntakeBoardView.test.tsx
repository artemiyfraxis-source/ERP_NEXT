import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { PageWindow } from "./PageWindow";
import { buildBoard, nameParts, type BoardRights } from "./intakeBoard";
import { CardMenu, IntakeBoard } from "./IntakeBoardView";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";
import { formatNumber } from "./format";
import { shippedText } from "./ProductionIntakePage";

const both: BoardRights = { canManage: true, canWarehouse: true, canDispatch: true };
const line = (item_index: string, name: string) => ({ id: item_index, good_id: "g", project: "708К.1", item_index, article: "", name, requested: "1", picked: "1", shortage: "0", unit: "шт", grn: null });
const packed = {
  id: "s1", number: "ОТГ-1", version: 1, created_at: "2026-11-05T09:00:00", status: "Упакована", customer: "ООО «Научно-производственное предприятие Длинное»",
  receiver: "", shipping_point: "", contact: "", phone: "", terms: null, carrier: "", deadline: null, upd_type: null, upd_number: "", upd_date: null, upd_url: "",
  pl_number: "PL708К.1-1", dn_number: "", track_number: "", packed_at: null, shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [],
  inherited: [], missing_data: [], missing_ship: [], ready_to_ship: false,
  lines: [line("КБ1", "Кабельная сборка 1225-01 L=500"), line("КБ2", "Кабельная сборка 1225-02 L=750"), line("КБ3", "Кабельная сборка 1226-01")],
} as unknown as DispatchShipment;

const board = (cards = buildBoard({ rows: [], shipments: [packed], addressees: [], rights: both, now: new Date("2026-11-09T12:00:00+01:00") })) => render(
  <IntakeBoard cards={cards} busy={false} rights={{ canManage: true, canWarehouse: true, canPrint: false }} initial={{}} picked={null}
    onOpen={() => undefined} onAction={() => undefined} onPrint={() => undefined} menuOf={() => []} columnTools={() => null} onJournal={() => undefined} />);

beforeEach(() => window.localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("карточка доски «Приёмка с производства»", () => {
  it("проект, PL и «⋯» — в первой строке, заказчик — целиком своей строкой", () => {
    board();
    const card = within(screen.getByRole("region", { name: "Упаковано" })).getByRole("article");
    const head = card.querySelector(".board-card-head")!;
    expect(within(head as HTMLElement).getByRole("button", { name: /^Открыть 708К\.1/ })).toHaveTextContent(/^708К\.1$/);
    expect(head.querySelector(".board-card-pl")).toHaveTextContent("PL708К.1-1");
    const org = card.querySelector(".board-card-org")!;
    expect(org).toHaveTextContent("ООО «Научно-производственное предприятие Длинное»");
    expect(org).toHaveAttribute("title", "ООО «Научно-производственное предприятие Длинное»");
  });

  it("имя КБ — целиком и своей строкой, выделена та часть, которой КБ различаются", () => {
    board();
    const names = [...document.querySelectorAll(".kb-list td.nm")];
    expect(names.map((cell) => cell.textContent)).toEqual(["Кабельная сборка 1225-01 L=500", "Кабельная сборка 1225-02 L=750", "Кабельная сборка 1226-01"]);
    expect(names.map((cell) => cell.querySelector("b")!.textContent)).toEqual(["1225-01 L=500", "1225-02 L=750", "1226-01"]);
  });

  it("пустая «На отгрузку» не требует ТК и трека: самовывозу они не нужны", () => {
    board([]);
    const empty = within(screen.getByRole("region", { name: "На отгрузку" })).getByText(/Готового к отгрузке нет/);
    expect(empty.textContent).toBe("Готового к отгрузке нет.");
    expect(empty.textContent).not.toMatch(/ТК|трек/);
  });
});

describe("«Производство»: сдано цехом и остаток заказа — разными словами (владелец 21.12)", () => {
  const kb = (project: string, over: Partial<IntakeRow>) => ({
    project, customer: "ООО «Пример»", deadline: null, item_index: "КБ1", name: "Жгут", unit: "шт", stage: "Готово", project_stage: "Готово",
    needed: "0", launched: "0", delivered: "0", accepted: "0", packed: "0", sent: "0", remaining: "0", good_id: "g", good_version: 1, grn: null, location: "", tasks: [], ...over,
  }) as IntakeRow;
  it("принятое — «принято N из M · осталось K» с «можно принять» на «Готово», а «ждёт приёмки» — только у сданного цехом", () => {
    const rows = [kb("901К.1", { needed: "90", accepted: "80", remaining: "10" }), kb("902К.1", { needed: "70", accepted: "50", remaining: "20" }),
      kb("903К.1", { needed: "1000", accepted: "300", remaining: "700" }), kb("904К.1", { stage: "В работе", project_stage: "В работе", needed: "70", launched: "70", delivered: "70", accepted: "50", remaining: "20" })];
    board(buildBoard({ rows, shipments: [], addressees: [], rights: both, now: new Date("2026-12-21T12:00:00+01:00") }));
    const column = screen.getByRole("region", { name: "Производство" });
    const text = (project: string) => within(column).getByRole("button", { name: new RegExp(`^Открыть ${project}`) }).closest("article")!.querySelector(".kb-list")!.textContent!.replace(/\u00a0/g, " ");
    expect(text("901К.1")).toBe("КБ1Жгутпринято 80 из 90 · осталось 10можно принять");
    expect(text("902К.1")).toBe("КБ1Жгутпринято 50 из 70 · осталось 20можно принять");
    expect(text("903К.1")).toBe(`КБ1Жгутпринято 300 из ${formatNumber(1000).replace(/\u00a0/g, " ")} · осталось 700можно принять`);
    expect(text("904К.1")).toBe("КБ1Жгутсдано цехом 20 · принято 50 из 70ждёт приёмки");
    expect(column.textContent).not.toMatch(/сдал/);
    expect(within(column).getAllByRole("button", { name: /^Принять КБ1/ })).toHaveLength(4);
  });
});

describe("nameParts", () => {
  const own = (names: string[]) => nameParts(names).map((part) => part.own);
  it("имя не теряет ни буквы, своя часть начинается после пробела, точки или дефиса", () => {
    const drawings = ["Кабельная сборка АБВГ.002.02.00000.203.00", "Кабельная сборка АБВГ.002.02.00000.208.00"];
    expect(nameParts(drawings)).toEqual([{ same: "Кабельная сборка АБВГ.002.02.00000.", own: "203.00" }, { same: "Кабельная сборка АБВГ.002.02.00000.", own: "208.00" }]);
    for (const names of [drawings, ["Жгут, тип 1", "Жгут, тип 2"], ["Кабельная сборка", "Кабельная сборка RG58"]]) expect(nameParts(names).map((part) => part.same + part.own)).toEqual(names);
    expect(own(["Жгут питания стойки", "Жгут питания блока"])).toEqual(["стойки", "блока"]);
  });
  it("нечего выделять: одно имя, одинаковые, без общего начала, пустое", () => {
    for (const names of [["Кабельная сборка 1225"], ["Жгут А", "Жгут А"], ["Жгут", "Кабель"], ["Жгут А", ""], []]) expect(own(names)).toEqual(names);
  });
});

describe("итог «Отгрузить все готовые»", () => {
  it("глагол согласован с числом", () => {
    expect(shippedText(1)).toBe("Отгружена 1 отправка");
    expect(shippedText(3)).toBe("Отгружены 3 отправки");
    expect(shippedText(5)).toBe("Отгружено 5 отправок");
    expect(shippedText(21)).toBe("Отгружена 21 отправка");
    expect(shippedText(12)).toBe("Отгружено 12 отправок");
  });
});

describe("карточка говорит один раз (критика 22.12, I3)", () => {
  const kbRow = { project: "614К.1", customer: "ООО «Пример»", deadline: null, item_index: "КБ2", name: "Жгут питания блока", unit: "шт", stage: "Готово", project_stage: "Готово",
    needed: "40", launched: "40", delivered: "40", accepted: "40", packed: "35", sent: "0", remaining: "0", good_id: "g", good_version: 1, grn: null, location: "", tasks: [],
    pack_permission_remaining: "0" } as unknown as IntakeRow;
  it("нет разрешения: пилюля в строке КБ и одна кнопка — без блока «Менеджер»", () => {
    board(buildBoard({ rows: [kbRow], shipments: [], addressees: [], rights: both, now: new Date(2026, 11, 22, 12) }));
    const card = within(screen.getByRole("region", { name: "Принято" })).getByRole("article");
    expect(card.querySelector(".todo, .todo-wait")).toBeNull();
    expect(within(card).getByText("нет разрешения")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Разрешить упаковку…" })).toBeInTheDocument();
    expect(card.textContent!.match(/разреш/gi)).toHaveLength(2);
  });
});

describe("доска целиком (обход 26.12: INT-21, INT-25)", () => {
  const now = new Date("2026-11-09T12:00:00+01:00");
  const sent = (index: number, over: Partial<DispatchShipment> = {}) => ({ ...packed, id: `g${index}`, status: "Отгружена", shipped_at: "2026-11-05", customer: "ООО «Пример»", terms: "САМОВЫВОЗ", upd_type: "ЭДО", upd_number: `${index}`,
    pl_number: `PL${index}К.1-1`, lines: [{ ...line("КБ1", "Жгут питания"), project: `${index}К.1`, grn: `ГП.26.00000${index}` }], ...over }) as unknown as DispatchShipment;
  const cards = (extra: DispatchShipment[] = []) => buildBoard({ rows: [], shipments: [packed, sent(10), sent(11), sent(12, { upd_number: "" }), sent(13, { status: "Закрыта", upd_url: "/f/1" }), ...extra], addressees: [], rights: both, now });
  const column = (name: string) => screen.getByRole("region", { name });
  const inColumn = (name: string) => [...column(name).querySelectorAll("[data-card]")].map((card) => card.getAttribute("data-card"));
  /** Сканер печатает туда, где фокус; Enter, которого экран себе не забрал, нажимает кнопку под фокусом — как в браузере.
   *  Ответ — прошёл ли Enter (`false` — экран его забрал). */
  const press = (key: string) => {
    const at = document.activeElement ?? document.body; const goes = fireEvent.keyDown(at, { key });
    if (goes && key === "Enter" && at instanceof HTMLButtonElement) fireEvent.click(at);
    return goes;
  };
  const scan = (code: string) => [...code, "Enter"].map(press).at(-1);
  const phone = () => vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("640px"), addEventListener: () => undefined, removeEventListener: () => undefined }));

  it("ждущие только файла УПД — одной свёрнутой строкой с числом; сначала те, где нет №; закрытые последними", () => {
    board(cards());
    expect(inColumn("Отгружено")).toEqual(["s:g12", "s:g13"]);
    const group = within(column("Отгружено")).getByRole("button", { name: /Ждут файл УПД · 2 отправки · 2 КБ/ });
    expect(group).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(group);
    expect(inColumn("Отгружено")).toEqual(["s:g12", "s:g10", "s:g11", "s:g13"]);
    const card = column("Отгружено").querySelector<HTMLElement>('[data-card="s:g10"]')!;
    expect(within(card).getByRole("button", { name: "Загрузить УПД…" })).toBeInTheDocument();
    expect(card.querySelector(".card-foot")).toHaveTextContent(/^отгружено 05\.11$/);
  });

  it("поиск раскрывает группу: найденное не прячется; сброс возвращает её свёрнутой", () => {
    board(cards());
    fireEvent.change(screen.getByLabelText("Поиск по доске"), { target: { value: "11К.1" } });
    expect(inColumn("Отгружено")).toEqual(["s:g11"]);
    fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
    expect(inColumn("Отгружено")).toEqual(["s:g12", "s:g13"]);
  });

  it("счётчик колонки называет, что считает", () => {
    board(cards());
    const count = (name: string) => column(name).querySelector(".board-count")!.textContent!.replace(/\s+/g, " ");
    expect(count("Отгружено")).toBe("4 отправки · 4 КБ");
    expect(count("Упаковано")).toBe("1 отправка · 3 КБ");
    fireEvent.change(screen.getByLabelText("Поиск по доске"), { target: { value: "11К.1" } });
    expect(count("Отгружено")).toBe("1 из 4 отправок · 1 КБ");
  });

  it("пустая стадия — полоса; открывается с пояснением и сворачивается обратно", () => {
    board(cards());
    fireEvent.click(within(column("Принято")).getByRole("button", { name: "Принято 0" }));
    expect(column("Принято")).toHaveTextContent("Принятого и не упакованного нет.");
    fireEvent.click(within(column("Принято")).getByRole("button", { name: "Свернуть" }));
    expect(within(column("Принято")).getByRole("button", { name: "Принято 0" })).toBeInTheDocument();
  });

  it("телефон: одна стадия, вкладки с числами; отборы — за кнопкой; отбор переводит туда, где есть карточки", () => {
    phone();
    board(cards());
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Производство 0", "Принято 0", "Упаковано 1", "На отгрузку 0", "Отгружено 4"]);
    expect(screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"))).toEqual(["Упаковано"]);
    fireEvent.click(screen.getByRole("tab", { name: "Отгружено 4" }));
    expect(screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"))).toEqual(["Отгружено"]);
    expect(screen.queryByRole("button", { name: "Мои действия" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Отбор" }));
    fireEvent.click(screen.getByRole("button", { name: "Мои действия" }));
    expect(screen.getByRole("button", { name: "Отбор · 1" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Поиск по доске"), { target: { value: "708К.1" } });
    expect(screen.getByRole("tab", { selected: true })).toHaveTextContent("Упаковано 1");
  });

  it("скан после щелчка по кнопке карточки ищет ГРН, снимает прежний отбор, а Enter сканера кнопку не нажимает", () => {
    const onAction = vi.fn();
    const all = cards([sent(20, { status: "Упакована", ready_to_ship: true, shipped_at: null } as Partial<DispatchShipment>)]);
    const props = { busy: false, rights: { canManage: true, canWarehouse: true, canPrint: false }, initial: {}, picked: null, onOpen: () => undefined, onAction, onPrint: () => undefined, menuOf: () => [], columnTools: () => null, onJournal: () => undefined };
    const view = render(<div><IntakeBoard cards={all} {...props} /></div>);
    fireEvent.click(screen.getByRole("button", { name: "Только с пробелами" }));
    fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
    const ship = screen.getByRole("button", { name: "Отгрузить" });
    fireEvent.click(ship); act(() => ship.focus());
    fireEvent.change(screen.getByLabelText("Заказчик"), { target: { value: "ООО «Пример»" } });
    let last: boolean | undefined;
    act(() => { last = scan("ГП.26.0000011"); });
    expect(last).toBe(false);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Поиск по доске")).toHaveValue("ГП.26.0000011");
    expect(screen.getByLabelText("Заказчик")).toHaveValue("");
    expect(inColumn("Отгружено")).toEqual(["s:g11"]);
    // Под «Отправками» и «Журналом» доска скрыта: скан там не её.
    view.rerender(<div hidden><IntakeBoard cards={all} {...props} /></div>);
    act(() => { scan("ГП.26.0000010"); });
    expect(screen.getByLabelText("Поиск по доске")).toHaveValue("ГП.26.0000011");
  });

  it("скан при открытом «⋯» тоже снимает «Заказчика» и чипы: найденная отправка видна", async () => {
    render(<IntakeBoard cards={cards()} busy={false} rights={{ canManage: true, canWarehouse: true, canPrint: false }} initial={{}} picked={null} onOpen={() => undefined} onAction={() => undefined}
      onPrint={() => undefined} menuOf={() => [{ label: "Изменить упаковку…", run: () => undefined }]} columnTools={() => null} onJournal={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Заказчик"), { target: { value: packed.customer } });
    fireEvent.click(screen.getByRole("button", { name: "Только с пробелами" }));
    fireEvent.click(within(column("Упаковано")).getByRole("button", { name: /^Ещё действия/ }));
    expect(screen.getByRole("menu")).toBeInTheDocument();
    act(() => { scan("ГП.26.0000011"); });
    await waitFor(() => expect(inColumn("Отгружено")).toEqual(["s:g11"]));
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByLabelText("Заказчик")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Только с пробелами" })).toHaveAttribute("aria-pressed", "false");
    // Набранное рукой отборы не трогает.
    fireEvent.click(screen.getByRole("button", { name: "Только с пробелами" }));
    fireEvent.change(screen.getByLabelText("Поиск по доске"), { target: { value: "11К.1" } });
    expect(screen.getByRole("button", { name: "Только с пробелами" })).toHaveAttribute("aria-pressed", "true");
  });

  it("тот же код ещё раз: группа, свёрнутая при отборе вручную, раскрывается", () => {
    board(cards());
    act(() => { scan("ГП.26.0000011"); });
    fireEvent.click(within(column("Отгружено")).getByRole("button", { name: /Ждут файл УПД/ }));
    expect(inColumn("Отгружено")).toEqual([]);
    act(() => { scan("ГП.26.0000011"); });
    expect(inColumn("Отгружено")).toEqual(["s:g11"]);
  });

  describe("тот же код ещё раз при открытом «⋯» — второй скан, а не то же значение поля", () => {
    const run = vi.fn();
    const show = (over: ReactNode = null) => render(<><IntakeBoard cards={cards()} busy={false} rights={{ canManage: true, canWarehouse: true, canPrint: false }} initial={{}} picked={null} onOpen={() => undefined}
      onAction={() => undefined} onPrint={() => undefined} menuOf={() => [{ label: "Отгрузить без УПД…", run }]} columnTools={() => null} onJournal={() => undefined} />{over}</>);
    const search = () => screen.getByLabelText("Поиск по доске");
    const openMenu = () => { fireEvent.click(screen.getAllByRole("button", { name: /^Ещё действия/ })[0]); expect(screen.getByRole("menu")).toBeInTheDocument(); };
    /** Скан, который экран забрал целиком: его Enter никуда не прошёл. */
    const caught = (code: string) => { let goes: boolean | undefined; act(() => { goes = scan(code); }); expect(goes).toBe(false); };
    const settle = () => act(async () => { await new Promise((done) => setTimeout(done, 5)); });
    beforeEach(() => run.mockClear());

    it("отбор, поставленный между сканами, снимается; меню закрыто, пункт не нажат", async () => {
      show();
      openMenu();
      caught("ГП.26.0000011");
      await settle();
      expect(inColumn("Отгружено")).toEqual(["s:g11"]);
      fireEvent.click(screen.getByRole("button", { name: "Мои действия" }));
      openMenu();
      caught("ГП.26.0000011");
      await settle();
      expect(screen.queryByRole("menu")).toBeNull();
      expect(run).not.toHaveBeenCalled();
      expect(search()).toHaveValue("ГП.26.0000011");
      expect(screen.getByRole("button", { name: "Мои действия" })).toHaveAttribute("aria-pressed", "false");
      expect(inColumn("Отгружено")).toEqual(["s:g11"]);
    });

    it("фокус ушёл с пункта (щёлкнули по полю меню) — скан всё равно доходит до доски", async () => {
      show();
      openMenu();
      act(() => { screen.getByRole("menu").focus(); });
      expect(screen.getByRole("menu")).toHaveFocus();
      caught("ГП.26.0000011");
      await settle();
      expect(screen.queryByRole("menu")).toBeNull();
      expect(inColumn("Отгружено")).toEqual(["s:g11"]);
      expect(run).not.toHaveBeenCalled();
    });

    it("стрелки с самого меню: вверх — последний пункт, вниз — первый", () => {
      render(<CardMenu label="963К.1" items={["Первый", "Второй", "Третий"].map((label) => ({ label, run }))} />);
      openMenu();
      for (const [key, label] of [["ArrowUp", "Третий"], ["ArrowDown", "Первый"], ["Home", "Первый"], ["End", "Третий"]] as const) {
        act(() => screen.getByRole("menu").focus());
        press(key);
        expect(screen.getByRole("menuitem", { name: label })).toHaveFocus();
      }
    });

    it("пункт под фокусом пропал после перечитывания — фокус на самом меню, а не на действии; скан доходит и посреди перечитывания ничего не нажимает", async () => {
      const board = (labels: string[]) => <IntakeBoard cards={cards()} busy={false} rights={{ canManage: true, canWarehouse: true, canPrint: false }} initial={{}} picked={null} onOpen={() => undefined}
        onAction={() => undefined} onPrint={() => undefined} menuOf={() => labels.map((label) => ({ label, run }))} columnTools={() => null} onJournal={() => undefined} />;
      const view = render(board(["Отгрузить без УПД…", "Изменить упаковку…"]));
      openMenu();
      view.rerender(board(["Изменить упаковку…"]));
      expect(screen.getByRole("menu")).toHaveFocus();
      // Знаки ушли мимо меню, перечитывание вернуло в него фокус, и пришёл Enter: перед ним набора нет, и нажать ему нечего.
      act(() => { (document.activeElement as HTMLElement).blur(); });
      for (const key of "ГП.26.0000011") press(key);
      view.rerender(board(["Изменить упаковку…"]));
      expect(screen.getByRole("menu")).toHaveFocus();
      press("Enter");
      expect(run).not.toHaveBeenCalled();
      caught("ГП.26.0000011");
      await settle();
      expect(inColumn("Отгружено")).toEqual(["s:g11"]);
      expect(run).not.toHaveBeenCalled();
    });

    it("над доской открыто окно: скан — его полю, доска и меню под ним не меняются", async () => {
      const typed = vi.fn();
      const view = show();
      openMenu();
      view.rerender(<><IntakeBoard cards={cards()} busy={false} rights={{ canManage: true, canWarehouse: true, canPrint: false }} initial={{}} picked={null} onOpen={() => undefined}
        onAction={() => undefined} onPrint={() => undefined} menuOf={() => [{ label: "Отгрузить без УПД…", run }]} columnTools={() => null} onJournal={() => undefined} />
        <PageWindow label="Упаковка" close={() => undefined}><input data-kit-scan="" aria-label="Скан" onKeyDown={(event) => typed(event.key)} /></PageWindow></>);
      act(() => screen.getByLabelText("Скан").focus());
      for (let time = 0; time < 2; time += 1) act(() => { scan("ГП.26.0000011"); });
      expect(screen.getByLabelText("Скан")).toHaveFocus();  // Enter — полю окна, а не пункту меню под ним
      await settle();
      expect(typed.mock.calls.map(([key]) => key).join("")).toBe("ГП.26.0000011Enter".repeat(2));
      expect(search()).toHaveValue("");
      expect(run).not.toHaveBeenCalled();
    });
  });

  it("телефон: последняя карточка стадии ушла — экран остаётся на стадии, вкладку не нажимали; скан ведёт к карточке", () => {
    phone();
    const props = { busy: false, rights: { canManage: true, canWarehouse: true, canPrint: false }, initial: {}, picked: null, onOpen: () => undefined, onAction: () => undefined, onPrint: () => undefined, menuOf: () => [], columnTools: () => null, onJournal: () => undefined };
    const ready = sent(20, { status: "Упакована", ready_to_ship: true, shipped_at: null } as Partial<DispatchShipment>);
    const of = (shipment: DispatchShipment) => buildBoard({ rows: [], shipments: [shipment, sent(10)], addressees: [], rights: both, now });
    const selected = () => screen.getByRole("tab", { selected: true }).textContent;
    const view = render(<IntakeBoard cards={of(ready)} {...props} />);
    expect(selected()).toBe("На отгрузку 1");
    act(() => { scan("ГП.26.0000020"); });
    expect(selected()).toBe("На отгрузку 1");
    view.rerender(<IntakeBoard cards={of(sent(20))} {...props} />);
    expect(selected()).toBe("На отгрузку 0");
    expect(screen.getByRole("region", { name: "На отгрузку" })).toHaveTextContent("Ничего не найдено.");
    act(() => { scan("ГП.26.0000020"); });
    expect(selected()).toBe("Отгружено 1");
    cleanup();
    const plain = render(<IntakeBoard cards={of(ready)} {...props} />);
    plain.rerender(<IntakeBoard cards={of(sent(20))} {...props} />);
    expect(selected()).toBe("На отгрузку 0");
    expect(screen.getByRole("region", { name: "На отгрузку" })).toHaveTextContent("Готового к отгрузке нет.");
  });
});
