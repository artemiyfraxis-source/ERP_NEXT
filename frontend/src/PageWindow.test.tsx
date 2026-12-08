import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InlineField } from "./InlineField";
import { PageWindow } from "./PageWindow";

afterEach(() => cleanup());

describe("PageWindow", () => {
  it("Esc с <body> закрывает окно (фокус упал после поля на месте)", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}><button>внутри</button></PageWindow>);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("закрывает только верхнее окно", () => {
    const lower = vi.fn(); const upper = vi.fn();
    render(<><PageWindow label="Нижнее" close={lower}>a</PageWindow><PageWindow label="Верхнее" close={upper}>b</PageWindow></>);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
    expect(lower).not.toHaveBeenCalled();
  });

  it("Esc внутри окна не срабатывает дважды", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}><button>внутри</button></PageWindow>);
    fireEvent.keyDown(screen.getByText("внутри"), { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("после Esc в поле фокус на карандаше, второй Esc закрывает окно", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>
      <InlineField name="n" label="№ УПД" value="" editable onSave={async () => undefined} /></PageWindow>);
    fireEvent.click(screen.getByRole("button", { name: "Изменить: № УПД" }));
    fireEvent.keyDown(screen.getByRole("textbox", { name: "№ УПД" }), { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Изменить: № УПД" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("чужой слой над окном: первый Esc закрывает слой, второй — окно", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    const layer = document.createElement("div");
    layer.className = "dialog-overlay";
    document.body.appendChild(layer);
    const onEsc = (event: KeyboardEvent) => { if (event.key === "Escape") layer.remove(); };
    document.addEventListener("keydown", onEsc);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(layer.isConnected).toBe(false);
    expect(close).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).toHaveBeenCalledTimes(1);
    document.removeEventListener("keydown", onEsc);
  });

  it("слой с data-esc-layer и role=menu не даёт окну закрыться", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    for (const attrs of [{ "data-esc-layer": "" }, { role: "menu" }]) {
      const layer = document.createElement("div");
      Object.entries(attrs).forEach(([key, value]) => layer.setAttribute(key, value));
      document.body.appendChild(layer);
      fireEvent.keyDown(document.body, { key: "Escape" });
      expect(close).not.toHaveBeenCalled();
      layer.remove();
    }
  });

  it("ввод через IME не закрывает окно", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    fireEvent.keyDown(document.body, { key: "Escape", isComposing: true });
    expect(close).not.toHaveBeenCalled();
  });

  it("вложенная пара: верхнее — последнее в документе, а не по порядку эффектов", () => {
    const lower = vi.fn(); const upper = vi.fn();
    const tree = (open: boolean) => <PageWindow label="Нижнее" close={lower}>
      {open && <PageWindow label="Вложенное" close={upper}>b</PageWindow>}</PageWindow>;
    const view = render(tree(false));
    view.rerender(tree(true)); // вложенное открыли позже нижнего
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
    expect(lower).not.toHaveBeenCalled();
  });

  it("палитра перед оверлеем в документе, фокус в её поле: Esc окно не закрывает", () => {
    const close = vi.fn();
    const palette = document.createElement("div");
    palette.className = "palette-scrim";
    palette.innerHTML = '<div class="palette" role="dialog"><input aria-label="Поиск" /></div>';
    document.body.appendChild(palette);
    render(<PageWindow label="Карточка" close={close}>a</PageWindow>);
    document.body.insertBefore(palette, document.body.firstChild);
    const input = palette.querySelector("input")!;
    input.focus();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    palette.remove();
  });

  it("фокус на body, попап role=dialog внутри окна: окно остаётся, попап цел", () => {
    const close = vi.fn();
    render(<PageWindow label="Карточка" close={close}><div role="dialog" aria-label="Попап">p</div></PageWindow>);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Попап" })).toBeInTheDocument();
  });

  it("слой внутри нижнего окна верхнее не удерживает", () => {
    const lower = vi.fn(); const upper = vi.fn();
    const tree = (open: boolean) => <PageWindow label="Нижнее" close={lower}><div role="listbox">l</div>
      {open && <PageWindow label="Верхнее" close={upper}>b</PageWindow>}</PageWindow>;
    const view = render(tree(false));
    view.rerender(tree(true));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(upper).toHaveBeenCalledTimes(1);
  });
});
