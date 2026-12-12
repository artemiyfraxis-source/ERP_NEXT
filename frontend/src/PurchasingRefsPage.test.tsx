import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./PurchasingSuppliers", () => ({ PurchasingSuppliers: () => <div>вкладка-поставщики</div> }));
vi.mock("./PurchasingItems", () => ({ PurchasingItems: () => <div>вкладка-номенклатура</div> }));
vi.mock("./PurchasingCatalog", () => ({ PurchasingCatalog: () => <div>вкладка-каталог</div> }));
vi.mock("./PurchasingSettings", () => ({ PurchasingSettings: () => <div>вкладка-настройки</div> }));

import { PurchasingRefsPage } from "./PurchasingRefsPage";

afterEach(() => { cleanup(); window.history.replaceState({}, "", "/"); });

describe("«Справочники → Закупка»: вкладка в адресе страницы", () => {
  it("щелчок по вкладке пишет ?tab=, вкладка по умолчанию адрес не удлиняет", () => {
    window.history.replaceState({}, "", "/?section=purchasingrefs&tab=settings");
    render(<PurchasingRefsPage />);
    expect(screen.getByText("вкладка-настройки")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Каталог закупок" }));
    expect(screen.getByText("вкладка-каталог")).toBeTruthy();
    expect(new URL(window.location.href).searchParams.get("tab")).toBe("catalog");
    expect(new URL(window.location.href).searchParams.get("section")).toBe("purchasingrefs");
    fireEvent.click(screen.getByRole("tab", { name: "Поставщики" }));
    expect(new URL(window.location.href).searchParams.get("tab")).toBeNull();
  });

  it("открывается на вкладке из адреса; незнакомое значение — «Поставщики»", () => {
    window.history.replaceState({}, "", "/?section=purchasingrefs&tab=items");
    const first = render(<PurchasingRefsPage />);
    expect(screen.getByText("вкладка-номенклатура")).toBeTruthy();
    first.unmount();
    window.history.replaceState({}, "", "/?section=purchasingrefs&tab=nope");
    render(<PurchasingRefsPage />);
    expect(screen.getByText("вкладка-поставщики")).toBeTruthy();
  });

  it("«Назад» возвращает прежнюю вкладку", () => {
    window.history.replaceState({}, "", "/?section=purchasingrefs&tab=catalog");
    render(<PurchasingRefsPage />);
    window.history.replaceState({}, "", "/?section=purchasingrefs&tab=settings");
    fireEvent(window, new PopStateEvent("popstate"));
    expect(screen.getByText("вкладка-настройки")).toBeTruthy();
  });
});
