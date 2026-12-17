import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DeadlineWindow, ReviewDefectsWindow } from "./ProjectEditWindows";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("project edit windows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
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
