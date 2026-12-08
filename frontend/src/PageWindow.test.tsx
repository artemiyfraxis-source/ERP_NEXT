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
});
