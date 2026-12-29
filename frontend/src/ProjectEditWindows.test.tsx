import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { KitsetAssembly } from "./api";
import { DeadlineWindow, ReviewDefectsWindow, RunChangeWindow } from "./ProjectEditWindows";
import { ProjectCloseDialog } from "./StageChangeDialog";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("project edit windows", () => {
  // «Сегодня» — раньше сроков из теста (02.01 и 15.01.2027): прошедшая дата просит второе нажатие. Подменяется только Date.
  afterEach(() => { vi.useRealTimers(); });
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-22T10:00:00+01:00"));
    vi.stubGlobal("fetch", vi.fn(async () => json({ card: {} })));
  });

  it("«Дедлайн»: было → станет, причина, запись журнала «Дедлайн»; Esc с введённым спрашивает", async () => {
    const saved = vi.fn();
    const close = vi.fn();
    render(<DeadlineWindow project="614К.1" current="2027-01-02" close={close} saved={saved} />);
    expect(screen.getByText("02.01.2027")).toBeTruthy(); // «Было» — текст, не поле
    expect(screen.getByRole("button", { name: "Поставить дедлайн" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Станет"), { target: { value: "2027-01-15" } });
    // Причина обязательна: ошибка — под полем.
    fireEvent.click(screen.getByRole("button", { name: "Поставить 15.01.2027" }));
    expect(document.getElementById("deadline-reason-error")?.textContent).toMatch(/почему сдвинули срок/);
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Почему сдвинули"), { target: { value: "заказчик перенёс приёмку" } });
    expect(screen.getByText(/«Дедлайн 02\.01\.2027 → 15\.01\.2027 · заказчик перенёс приёмку»/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(screen.getByText("Закрыть без сохранения? Введённое пропадёт.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правке" }));
    fireEvent.click(screen.getByRole("button", { name: "Поставить 15.01.2027" }));
    await waitFor(() => expect(close).toHaveBeenCalled());
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(decodeURIComponent(String(url))).toBe("/api/techcards/kitsets/614К.1/journal");
    expect(JSON.parse(String(init?.body))).toEqual({ kind: "deadline", text: "заказчик перенёс приёмку", deadline: "2027-01-15" });
    expect(saved).toHaveBeenCalled();
  });

  it("«Дедлайн»: первый срок — причина необязательна; дата в прошлом — предупреждение и второе нажатие", async () => {
    const close = vi.fn();
    render(<DeadlineWindow project="713К.4" current={null} close={close} saved={vi.fn()} />);
    expect(screen.getByText("Откуда срок (необязательно)")).toBeTruthy();
    expect(screen.queryByLabelText("Почему сдвинули")).toBeNull();
    fireEvent.change(screen.getByLabelText("Станет"), { target: { value: "2026-01-01" } });
    expect(screen.getByLabelText("Станет")).toHaveAttribute("min");
    expect(screen.getByRole("alert")).toHaveTextContent("Дата уже прошла — проект сразу станет просроченным");
    fireEvent.click(screen.getByRole("button", { name: "Поставить 01.01.2026" }));
    expect(fetch).not.toHaveBeenCalled();
    expect(document.getElementById("deadline-reason-error")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Всё равно поставить 01.01.2026" }));
    await waitFor(() => expect(close).toHaveBeenCalled());
    const [, init] = vi.mocked(fetch).mock.calls[0];
    expect(JSON.parse(String(init?.body))).toEqual({ kind: "deadline", text: "", deadline: "2026-01-01" });
  });

  it("«с погрешностями» спрашивает текст окном ERP, а не системным prompt", async () => {
    const prompt = vi.spyOn(window, "prompt");
    const save = vi.fn(async () => undefined);
    render(<ReviewDefectsWindow index="КБ1" close={vi.fn()} save={save} />);
    expect(screen.getByRole("button", { name: "Записать погрешности" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Какие погрешности"), { target: { value: "время опрессовки занижено" } });
    fireEvent.click(screen.getByRole("button", { name: "Записать погрешности" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("время опрессовки занижено"));
    expect(prompt).not.toHaveBeenCalled();
  });
});

/** Мышь и клавиатура (`pointer: fine`) или планшет. */
function pointer(fine: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: fine && query === "(pointer: fine)", addEventListener() {}, removeEventListener() {} }));
}

describe("курсор в первом поле окна (PRJ-16)", () => {
  beforeEach(() => { vi.restoreAllMocks(); vi.stubGlobal("fetch", vi.fn(async () => json({}))); });

  it("с мышью — в поле, после закрытия — на кнопке, которая открыла окно; на планшете — на самом окне", () => {
    pointer(true);
    const opener = document.body.appendChild(document.createElement("button"));
    opener.focus();
    const { unmount } = render(<DeadlineWindow project="713К.4" current={null} close={vi.fn()} saved={vi.fn()} />);
    expect(screen.getByLabelText("Станет")).toHaveFocus();
    unmount();
    expect(opener).toHaveFocus();
    opener.remove();
    pointer(false);
    render(<DeadlineWindow project="713К.4" current={null} close={vi.fn()} saved={vi.fn()} />);
    expect(screen.getByRole("dialog")).toHaveFocus();
  });

  it("причина отмены и погрешности ТК — тоже", () => {
    pointer(true);
    const { unmount } = render(<ReviewDefectsWindow index="КБ1" close={vi.fn()} save={vi.fn()} />);
    expect(screen.getByLabelText("Какие погрешности")).toHaveFocus();
    unmount();
    render(<ProjectCloseDialog project="713К.4" value="Отменён" apply={vi.fn()} onClose={vi.fn()} />);
    expect(screen.getByLabelText("Причина отмены проекта")).toHaveFocus();
  });
});

describe("«Изменить тираж»: карточку изменили в другой вкладке (PRJ-25)", () => {
  const assembly = { index: "КБ1", name: "Жгут", run: "10", components: [], kd: [] } as unknown as KitsetAssembly;
  const preview = (from: string, to: string) => ({ run_from: from, run_to: to, lines: [], refusals: [], warnings: [], tasks: 0, kit: null, kit_error: "", ordered: null, ship_error: "", reserve: false, journal: "" });
  const conflict = () => json({ detail: "Карточка проекта изменена конкурентно — обновите" }, 409);
  let version: number, card: unknown, calls: Array<{ url: string; body: Record<string, unknown> }>;

  beforeEach(() => {
    vi.restoreAllMocks();
    pointer(true);
    version = 7; calls = [];
    card = { project: "806К.1", version: 7, assemblies: [{ ...assembly, run: "15" }] };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = decodeURIComponent(String(input));
      const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : {};
      if (init?.method) calls.push({ url, body });
      if (url.endsWith("/806К.1")) return json(card);
      if (body.version !== version) return conflict();
      if (url.endsWith("/run/preview")) return json(preview("15", String(body.run)));
      return json({ res: { version: 8, run: String(body.run), run_from: "15" } });
    }));
  });

  it("говорит, что карточка изменилась, обновляет её на месте и сохраняет введённое по свежей версии", async () => {
    const saved = vi.fn(), close = vi.fn();
    render(<RunChangeWindow project="806К.1" assembly={assembly} version={5} close={close} saved={saved} />);
    fireEvent.change(screen.getByLabelText("Станет"), { target: { value: "20" } });
    fireEvent.change(screen.getByLabelText("Причина"), { target: { value: "заказчик добавил" } });
    expect(await screen.findByText(/Карточку проекта изменили после того, как вы открыли окно/)).toBeTruthy();
    expect(screen.getByText("карточка изменилась")).toBeTruthy();
    expect(screen.queryByText("считаю, что пересчитается")).toBeNull();
    expect(screen.getByRole("button", { name: "Изменить тираж 10 → 20" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Обновить карточку" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Изменить тираж 15 → 20" })).toBeEnabled());
    expect(screen.getByLabelText("Причина")).toHaveValue("заказчик добавил");
    fireEvent.click(screen.getByRole("button", { name: "Изменить тираж 15 → 20" }));
    await waitFor(() => expect(close).toHaveBeenCalled());
    expect(calls.at(-1)).toMatchObject({ body: { index: "КБ1", version: 7, reason: "заказчик добавил" } });
  });

  it("карточку изменили между предпросмотром и записью — тот же путь; снятой КБ тираж не меняют", async () => {
    const saved = vi.fn();
    render(<RunChangeWindow project="806К.1" assembly={{ ...assembly, run: "15" }} version={7} close={vi.fn()} saved={saved} />);
    fireEvent.change(screen.getByLabelText("Станет"), { target: { value: "20" } });
    fireEvent.change(screen.getByLabelText("Причина"), { target: { value: "заказчик добавил" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Изменить тираж 15 → 20" })).toBeEnabled());
    version = 9;
    card = { project: "806К.1", version: 9, assemblies: [{ ...assembly, excluded: { who: "Т", at: "2026-12-26T10:00:00", reason: "нет в расчёте" } }] };
    fireEvent.click(screen.getByRole("button", { name: "Изменить тираж 15 → 20" }));
    fireEvent.click(await screen.findByRole("button", { name: "Обновить карточку" }));
    expect(await screen.findByText(/КБ1 снята с заказа — тираж ей не меняют/)).toBeTruthy();
    expect(saved).not.toHaveBeenCalled();
  });

  it("тот же тираж уже поставили в другой вкладке — менять нечего, и это сказано", async () => {
    render(<RunChangeWindow project="806К.1" assembly={assembly} version={5} close={vi.fn()} saved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Станет"), { target: { value: "15" } });
    fireEvent.click(await screen.findByRole("button", { name: "Обновить карточку" }));
    expect(await screen.findByText(/Карточка обновлена: тираж КБ1 сейчас 15 шт/)).toBeTruthy();
    expect(screen.getByText("введите новый тираж")).toBeTruthy();
  });
});
