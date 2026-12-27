import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { kitsetsApi, NO_CONNECTION, type KitsetJournalEvent, type ProjectTrackEntry } from "./api";
import { forgetPersonalViews } from "./personalViews";
import { historyEntries, historyLines, ProjectTrack, ranges, trackOrder, trackWhen, type HistoryFacts } from "./ProjectTrack";

type Entry = ProjectTrackEntry & { history?: HistoryFacts };
const row = (at: string | null, history: HistoryFacts, item_index = "", own: object = {}): Entry => ({ at, module: "Проекты", kind: "x", ref: "", status: "", item_index, history, ...own });
const stage = (at: string, was: string, now: string, kb: string, more: Partial<HistoryFacts> = {}) => row(at, { what: "Этап", group: "stages", was, now, who: "Соколов", ...more }, kb);
const lines = (entries: Entry[]) => historyLines(historyEntries(entries, []));

const entries: Entry[] = [
  row("2026-10-01T09:00:00", { what: "Проект заведён", group: "scope", now: "из расчёта", who: "Соколов" }),
  ...Array.from({ length: 18 }, (_, i) => stage("2026-10-04T14:30:00", "Новый", "В работе", `КБ${i + 1}`)),
  row("2026-10-05T09:05:00", { what: "Отметка «КБ набрана»", group: "stages", was: "авто", now: "да", who: "Соколов" }),
  row("2026-10-05T09:06:00", { what: "Дедлайн", group: "scope", was: "без дедлайна", now: "14.12.2026", note: "при заведении", who: "Соколов" }),
  row("2026-10-05T09:07:00", { what: "Тираж", group: "scope", was: "1000", now: "70", note: "причина: из расчёта" }, "КБ1"),
  row("2026-10-06T00:00:00", { what: "Входной контроль", group: "supply", now: "сейчас: Принято", number: "FRX.26.0000001" }, "КБ2"),
  row(null, { what: "Принято на склад ГП", group: "ship", now: "2 из 2 шт" }, "КБ3"),
  row("2026-10-07T10:00:00", { what: "Комментарий", group: "notes", now: "первая строка\nвторая", who: "Лебедева" }),
  { at: null, module: "Отгрузка", kind: "Готовая продукция ожидается", ref: "708К.4КБ9", status: "В очереди: 4 шт", item_index: "КБ9" },
];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const table = () => screen.getByRole("table");
const cells = () => within(table()).getAllByRole("row").slice(1).map((line) => within(line).getAllByRole("cell").map((cell) => cell.textContent));

describe("ProjectTrack — «История» проекта", () => {
  beforeEach(() => { vi.restoreAllMocks(); localStorage.clear(); forgetPersonalViews(); });
  afterEach(cleanup);

  it("один список: когда, что, КБ, было → стало, кто; новое сверху; смена этапа 18 КБ — одна строка", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) => json({ project: "708К.4", entries }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ProjectTrack project="708К.4" />);
    expect(screen.getByText("Загрузка…")).toBeTruthy();
    await screen.findByRole("table");
    expect(decodeURIComponent(String(fetchMock.mock.calls[0][0]))).toBe("/api/techcards/kitsets/708К.4/track");
    const headers = within(table()).getAllByRole("columnheader").map((cell) => cell.textContent?.replace(/[▲▼\s]+$/, ""));
    expect(headers).toEqual(["Когда", "Что", "КБ", "Было → стало", "Кто"]);
    expect(cells()).toEqual([
      ["07.10.2026 10:00", "Комментарий", "—", "первая строка\nвторая", "Лебедева"],
      ["06.10.2026", "Входной контроль", "КБ2", "FRX.26.0000001 · сейчас: Принято", "—"],
      ["05.10.2026 09:07", "Тираж", "КБ1", "1000 → 70 · причина: из расчёта", "—"],
      ["05.10.2026 09:06", "Дедлайн", "—", "без дедлайна → 14.12.2026 · при заведении", "Соколов"],
      ["05.10.2026 09:05", "Отметка «КБ набрана»", "—", "авто → да", "Соколов"],
      ["04.10.2026 14:30", "Этап", "КБ1–КБ18", "Новый → В работе", "Соколов"],
      ["01.10.2026 09:00", "Проект заведён", "—", "из расчёта", "Соколов"],
      ["—", "Принято на склад ГП", "КБ3", "2 из 2 шт", "—"],
    ]);
    expect(document.body.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
    expect(table().textContent).not.toContain("В очереди");  // ещё не случилось — не история
  });

  it("отборы — только те, что есть; поиск находит КБ внутри «КБ1–КБ18»", async () => {
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries });
    render(<ProjectTrack project="708К.4" />);
    await screen.findByRole("table");
    const chips = within(screen.getByRole("group", { name: "Быстрый отбор" })).getAllByRole("button").map((chip) => chip.textContent);
    expect(chips).toEqual(["Все · 8", "Без задач · 8", "Этапы · 2", "Сроки и состав · 3", "Снабжение · 1", "Отгрузка · 1", "Комментарии · 1"]);
    fireEvent.change(screen.getByLabelText("Поиск: История проекта"), { target: { value: "КБ7" } });
    expect(cells().map((line) => line[2])).toEqual(["КБ1–КБ18"]);
    fireEvent.change(screen.getByLabelText("Поиск: История проекта"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Сроки и состав · 3" }));
    expect(cells().map((line) => line[1])).toEqual(["Тираж", "Дедлайн", "Проект заведён"]);
  });

  it("задачи, которые ERP завёл сам, по умолчанию не показаны: они под чипом «Задачи», всё сразу — «Все»", async () => {
    const task = (n: number) => row(`2026-10-08T10:0${n}:00`, { what: "Задача разделу", group: "tasks", now: "Отгрузка", who: "ERP" }, `КБ${n}`);
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries: [...entries, task(1), task(2), task(3)] });
    render(<ProjectTrack project="708К.4" />);
    await screen.findByRole("table");
    expect(screen.getByRole("button", { name: "Без задач · 8" })).toHaveAttribute("aria-pressed", "true");
    expect(table()).not.toHaveTextContent("Задача разделу");
    fireEvent.click(screen.getByRole("button", { name: "Задачи · 3" }));
    expect(cells().map((line) => line[1])).toEqual(["Задача разделу", "Задача разделу", "Задача разделу"]);
    fireEvent.click(screen.getByRole("button", { name: "Все · 11" }));
    expect(cells()).toHaveLength(11);
    // Выбранное запоминается, и «Все» тоже: следующий проект открывается так же.
    cleanup();
    render(<ProjectTrack project="708К.5" />);
    await screen.findByRole("table");
    expect(screen.getByRole("button", { name: "Все · 11" })).toHaveAttribute("aria-pressed", "true");
  });

  it("поиск говорит, сколько найденного осталось в задачах, и показывает одним нажатием", async () => {
    const task = (n: number) => row(`2026-10-08T10:0${n}:00`, { what: "Задача разделу", group: "tasks", now: "Отгрузка КБ2", who: "ERP" }, "КБ2");
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries: [...entries, task(1), task(2), task(3)] });
    render(<ProjectTrack project="708К.4" />);
    await screen.findByRole("table");
    expect(screen.queryByText(/в задачах/)).toBeNull();
    fireEvent.change(screen.getByLabelText("Поиск: История проекта"), { target: { value: "КБ2" } });
    expect(screen.getByRole("status")).toHaveTextContent("ещё 3 в задачах — показать");
    const before = cells().length;
    fireEvent.click(screen.getByRole("button", { name: "показать" }));
    expect(cells()).toHaveLength(before + 3);
    expect(screen.queryByText(/в задачах/)).toBeNull();
  });

  it("складывает только одинаковое: другое «было», другой человек, другая минута и повтор той же КБ — свои строки", () => {
    const folded = (list: Entry[]) => lines(list).map((line) => `${ranges(line.kbs).join(", ")}: ${line.was} → ${line.now}`);
    expect(folded([stage("2026-10-04T14:30:01", "Новый", "Готово", "КБ1"), stage("2026-10-04T14:30:02", "В работе", "Готово", "КБ2"),
      stage("2026-10-04T14:30:03", "Новый", "Готово", "КБ3"), stage("2026-10-04T14:30:04", "Новый", "Готово", "КБ4", { who: "Васин" }), stage("2026-10-04T14:31:00", "Новый", "Готово", "КБ5")]))
      .toEqual(["КБ5: Новый → Готово", "КБ4: Новый → Готово", "КБ2: В работе → Готово", "КБ1, КБ3: Новый → Готово"]);
    // Вперёд, назад и снова вперёд за одну минуту — три строки, а не две.
    expect(folded([stage("2026-10-04T14:30:01", "Новый", "Готово", "КБ1"), stage("2026-10-04T14:30:02", "Готово", "Новый", "КБ1"), stage("2026-10-04T14:30:03", "Новый", "Готово", "КБ1")]))
      .toHaveLength(3);
    // Два одинаковых комментария за минуту — два комментария.
    const note = row("2026-10-04T14:30:00", { what: "Комментарий", group: "notes", now: "да" });
    expect(lines([note, note])).toHaveLength(2);
  });

  it("номера заявок складываются промежутком, хвост каждой КБ остаётся при ней", () => {
    const request = (n: number) => row("2026-10-04T14:30:00", { what: "Отправлено на комплектацию", group: "supply", now: "сейчас: Закрыто", number: `REQ.26.00001${n}` }, `КБ${n}`);
    const [sent] = lines([request(64), request(65), request(66), request(70)]);
    expect([ranges(sent.kbs), ranges(sent.numbers)]).toEqual([["КБ64–КБ66", "КБ70"], ["REQ.26.0000164–REQ.26.0000166", "REQ.26.0000170"]]);
    const closing = (kb: string, detail: string) => stage("2026-10-04T14:30:00", "В работе", "Готово", kb, { detail });
    expect(lines([closing("КБ1", "закрыто: ПЗ-1"), closing("КБ2", "закрыто: ПЗ-2")])[0].list).toEqual(["КБ1: закрыто: ПЗ-1", "КБ2: закрыто: ПЗ-2"]);
    expect(lines([closing("КБ1", "закрыто: ПЗ-1")])[0].note).toBe("закрыто: ПЗ-1");
  });

  it("замечания обновления — строками; длинный перечень целиком — в окне", async () => {
    const notes = Array.from({ length: 9 }, (_, i) => `КБ${i + 1}: тираж 1 → 2 по расчёту.`);
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries: [
      row("2026-10-04T14:30:00", { what: "Обновлено из расчёта", group: "scope", now: "КБ в заказе 9, строк состава 41", who: "Соколов", lines: notes })] as never });
    render(<ProjectTrack project="708К.4" />);
    await screen.findByRole("table");
    expect(within(table()).getAllByRole("listitem").map((item) => item.textContent)).toEqual(notes.slice(0, 4));
    fireEvent.click(screen.getByRole("button", { name: "Ещё 5 строк" }));
    const dialog = screen.getByRole("dialog", { name: "Обновлено из расчёта 04.10.2026 14:30" });
    expect(within(dialog).getAllByRole("listitem").map((item) => item.textContent)).toEqual(notes);
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  const journal: KitsetJournalEvent[] = [
    { id: "2", occurred_at: "2026-10-05T10:00:00", who: "РП", kind: "Этап КБ", blocker: "", text: "сделали вживую", item_index: "КБ1", value: "Готово" },
    { id: "1", occurred_at: "2026-10-03T10:00:00", who: "", kind: "Отметка плана", blocker: "", text: "", item_index: "", value: "2026-11-30" },
  ];

  it("ответ прежнего сервера без `history`: его записи и журнал карточки одним списком, этап не дважды", async () => {
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries: [
      { at: "2026-10-04T14:30:00", module: "Техкарты", kind: "Техкарта выдана", ref: "708К.4КБ1", status: "Выдана", item_index: "КБ1" },
      { at: "2026-10-05T10:00:00", module: "Производство", kind: "Этап КБ", ref: "Готово", status: "выставлен вручную · РП", item_index: "КБ1" },
    ] });
    render(<ProjectTrack project="708К.4" journal={journal} />);
    await screen.findByRole("table");
    expect(cells()).toEqual([
      ["05.10.2026 10:00", "Этап КБ", "КБ1", "Готово · причина: сделали вживую", "РП"],
      ["04.10.2026 14:30", "Техкарта выдана", "КБ1", "708К.4КБ1 · Выдана", "—"],
      ["03.10.2026 10:00", "Отметка плана", "—", "30.11.2026", "—"],
    ]);
  });

  it("список не прочитан: ошибка плашкой и последние записи журнала под ней; без журнала — только ошибка", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Нет доступа к разделу" }, 403)));
    const { unmount } = render(<ProjectTrack project="708К.4" journal={journal} />);
    expect((await screen.findByRole("alert")).textContent).toBe("Нет доступа к разделу Ниже — последние записи журнала проекта.");
    expect(cells()).toHaveLength(2);
    unmount();
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    render(<ProjectTrack project="708К.4" />);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(NO_CONNECTION));
    expect(screen.queryByText("Загрузка…")).toBeNull();
  });

  it("пустая история говорит об этом", async () => {
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries: [] });
    render(<ProjectTrack project="708К.4" journal={[]} />);
    expect(await screen.findByText("Записей пока нет.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("поздний ответ прежнего чтения не ложится поверх нового; строки держатся, пока список перечитывается", async () => {
    const answers: Array<(value: { project: string; entries: Entry[] }) => void> = [];
    vi.spyOn(kitsetsApi, "track").mockImplementation(() => new Promise((done) => { answers.push(done as never); }));
    const said = (now: string) => ({ project: "708К.4", entries: [row("2026-10-04T14:30:00", { what: "Комментарий", group: "notes", now })] });
    const view = render(<ProjectTrack project="708К.4" version="1" />);
    await act(async () => answers[0](said("первый")));
    view.rerender(<ProjectTrack project="708К.4" version="2" />);
    view.rerender(<ProjectTrack project="708К.4" version="3" />);
    expect(cells()[0][3]).toBe("первый");
    await act(async () => answers[2](said("третий")));
    await act(async () => answers[1](said("второй")));
    expect(cells()[0][3]).toBe("третий");
  });

  it("«Когда» — часы цеха и порядок по ним; другое время на листе ТК стоит в записи; щелчок по «Когда» переворачивает", async () => {
    const entry = (at: string, what: string, own: object = {}) => row(at, { what, group: "make", now: "готово" }, "", own);
    vi.spyOn(kitsetsApi, "track").mockResolvedValue({ project: "708К.4", entries: [
      entry("2026-12-01T10:00:00+01:00", "Старый лист", { at_local: "2026-12-01T12:00:00" }),
      entry("2026-12-01T11:00:00+01:00", "Правка"),
      entry("2026-12-01T11:30:00+01:00", "Новый лист", { at_local: "2026-12-01T11:30:00" }),
    ] });
    render(<ProjectTrack project="708К.4" />);
    await screen.findByRole("table");
    // Раньше лист выпуска 12:00 стоял под строкой 11:00: показывалось время листа, а порядок шёл по моменту.
    expect(cells().map((line) => [line[0], line[1], line[3]])).toEqual([
      ["01.12.2026 11:30", "Новый лист", "готово"],
      ["01.12.2026 11:00", "Правка", "готово"],
      ["01.12.2026 10:00", "Старый лист", "готово · время на листе 01.12.2026 12:00"],
    ]);
    fireEvent.click(screen.getByRole("button", { name: /^Когда/ }));
    expect(cells().map((line) => line[1])).toEqual(["Старый лист", "Правка", "Новый лист"]);
  });

  it("время без пояса — часы цеха: 10:30 между 11:00 и 10:00 зимой и летом; осенний повторный час — по моменту", () => {
    const order = (...moments: string[]) => trackOrder(moments.map((at) => ({ at }))).map((entry) => entry.at);
    for (const [day, offset] of [["2026-12-01", "+01:00"], ["2026-07-01", "+02:00"]]) {
      const [ten, half, eleven] = [`${day}T10:00:00${offset}`, `${day}T10:30:00`, `${day}T11:00:00${offset}`];
      expect(order(ten, eleven, half)).toEqual([ten, half, eleven]);
      expect(lines([row(ten, { what: "a", group: "x" }), row(eleven, { what: "a", group: "x" }), row(half, { what: "a", group: "x" })]).map((line) => line.shown.slice(-5))).toEqual(["11:00", "10:30", "10:00"]);
    }
    expect(order("2026-10-25T02:10:00+01:00", "2026-10-25T02:50:00+02:00")).toEqual(["2026-10-25T02:50:00+02:00", "2026-10-25T02:10:00+01:00"]);
    // Момент в UTC стоит в своём дне цеха: 23:30Z 1 декабря — уже 2 декабря.
    expect(order("2026-12-02T00:10:00+01:00", "2026-12-01T23:30:00+00:00", "2026-12-01T00:00:00")).toEqual(["2026-12-01T00:00:00", "2026-12-02T00:10:00+01:00", "2026-12-01T23:30:00+00:00"]);
  });

  it("порядок дня: сначала записи со временем, затем известные только днём, без даты — в конце (ПР-9)", () => {
    const day = [
      { at: "2026-10-10T00:00:00", kind: "Входной контроль" },
      { at: null, kind: "Отправка запланирована" },
      { at: "2026-10-10T21:53:00", kind: "Заявка на закупку" },
      { at: "2026-10-09T08:00:00", kind: "Карточка проекта" },
      { at: "2026-10-10T00:00:00", kind: "Отправка уехала" },
      { at: "2026-10-10T09:15:00", kind: "Техкарта выдана" },
    ];
    expect(trackOrder(day).map((entry) => entry.kind)).toEqual([
      "Карточка проекта", "Техкарта выдана", "Заявка на закупку", "Входной контроль", "Отправка уехала", "Отправка запланирована",
    ]);
  });

  it("момент: полночь — только день, иначе минуты, без даты — прочерк", () => {
    expect(trackWhen(null)).toBe("—");
    expect(trackWhen("2026-10-04T00:00:00")).toBe("04.10.2026");
    expect(trackWhen("2026-10-04T14:30:00")).toBe("04.10.2026 14:30");
    expect(trackWhen("2026-10-04T00:00:00.000000")).toBe("04.10.2026");
  });

  it("промежутки: от трёх подряд, по номеру, без повторов", () => {
    expect(ranges(["КБ10", "КБ2", "КБ1", "КБ3", "КБ3", "КБ5", "КБ6"])).toEqual(["КБ1–КБ3", "КБ5", "КБ6", "КБ10"]);
    expect(ranges(["КБ1А", "без номера"])).toEqual(["без номера", "КБ1А"]);
  });
});
