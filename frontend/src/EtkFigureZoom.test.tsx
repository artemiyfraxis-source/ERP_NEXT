import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { EtkFigureZoom } from "./EtkFigureZoom";

afterEach(cleanup);
const SVG = '<svg viewBox="0 0 10 10"><text>рисунок</text></svg>';
const later = () => new Promise((resolve) => setTimeout(resolve, 5));

describe("EtkFigureZoom", () => {
  it("shows the figure inline and opens it in a dialog on click", () => {
    render(<EtkFigureZoom title="Резка проводов" svg={SVG} />);
    const trigger = screen.getByRole("button", { name: "Увеличить рисунок" });
    expect(trigger.querySelectorAll("svg")).toHaveLength(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "Резка проводов" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.querySelectorAll("svg")).toHaveLength(1);
  });

  it("is a native button, so Enter and Space open it; children work as the figure", () => {
    render(<EtkFigureZoom title="Схема"><p>схема ветви</p></EtkFigureZoom>);
    const trigger = screen.getByRole("button", { name: "Увеличить рисунок" });
    expect(trigger.tagName).toBe("BUTTON");
    expect(trigger.getAttribute("type")).toBe("button");
    fireEvent.click(trigger); // клик, который браузер шлёт кнопке на Enter и пробел
    expect(screen.getByRole("dialog").textContent).toContain("схема ветви");
  });

  it("closes by Esc, by the button and by the backdrop; focus returns to the figure", async () => {
    render(<EtkFigureZoom title="Схема" svg={SVG} />);
    const trigger = screen.getByRole("button", { name: "Увеличить рисунок" });
    const open = () => { trigger.focus(); fireEvent.click(trigger); };
    open();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    await later();
    expect(document.activeElement).toBe(trigger);
    open();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    open();
    fireEvent.mouseDown(document.querySelector("[data-page-window]") as HTMLElement);
    expect(screen.queryByRole("dialog")).toBeNull();
    await later();
    expect(document.activeElement).toBe(trigger);
  });
});
