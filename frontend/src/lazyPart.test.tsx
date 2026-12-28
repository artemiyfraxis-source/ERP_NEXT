import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { Suspense, useState, type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LazyPart, lazyPart } from "./lazySection";
import { PageWindow } from "./PageWindow";

// Окна и вкладки из своих кусков: части здесь объявлены внутри тестов, поэтому setup.ts их заранее не качает.
const STALE = "Failed to fetch dynamically imported module: /assets/Part-old.js";
const frame = (content: ReactNode) => <PageWindow label="Карточка" close={() => {}}><div className="panel">{content}</div></PageWindow>;
const Card = ({ name }: { name: string }) => <h2>Карточка {name}</h2>;
const chunk = { Card };

function serveVersion(version: string) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ version }), { status: 200 })));
}

/** Экран с набранным вводом и окном поверх: ввод не должен пострадать от куска окна. */
function Screen({ part: Part }: { part: typeof Card }) {
  const [open, setOpen] = useState("");
  const [text, setText] = useState("");
  return <Suspense fallback={<p>весь раздел пропал</p>}>
    <input aria-label="Набранное" value={text} onChange={(event) => setText(event.target.value)} />
    <button type="button" onClick={() => setOpen("А")}>Открыть</button>
    <button type="button" onClick={() => setOpen("")}>Закрыть</button>
    {open && <LazyPart key={open} frame={frame}><Part name={open} /></LazyPart>}
  </Suspense>;
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); window.sessionStorage.clear(); });

describe("LazyPart", () => {
  it("«Загрузка…» stands inside the window frame; the screen under it stays", async () => {
    let arrive: (module: typeof chunk) => void = () => {};
    const Part = lazyPart(() => new Promise<typeof chunk>((resolve) => { arrive = resolve; }), (module) => module.Card);
    render(<Screen part={Part} />);
    fireEvent.click(screen.getByRole("button", { name: "Открыть" }));
    expect(within(screen.getByRole("dialog", { name: "Карточка" })).getByText("Загрузка…")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Набранное" })).toBeInTheDocument();
    expect(screen.queryByText("весь раздел пропал")).toBeNull();
    await act(async () => { arrive(chunk); });
    expect(await screen.findByRole("heading", { name: "Карточка А" })).toBeInTheDocument();
  });

  it("a chunk that is gone: the message inside the window frame, no reload, what is typed stays; reopening asks again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serveVersion("v2");
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    const load = vi.fn<() => Promise<typeof chunk>>().mockRejectedValueOnce(new TypeError(STALE)).mockResolvedValue(chunk);
    const Part = lazyPart(load, (module) => module.Card);
    render(<Screen part={Part} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Набранное" }), { target: { value: "12 шт" } });
    fireEvent.click(screen.getByRole("button", { name: "Открыть" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Вышла новая версия — обновите страницу");
    // The frame is mounted anew for the message: it is the window that holds it.
    const dialog = screen.getByRole("dialog", { name: "Карточка" });
    expect(dialog).toContainElement(alert);
    expect(screen.getByRole("textbox", { name: "Набранное" })).toHaveValue("12 шт");
    expect(reload).not.toHaveBeenCalled();
    // The button is the person's own reload.
    fireEvent.click(within(dialog).getByRole("button", { name: "Обновить страницу" }));
    expect(reload).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
    fireEvent.click(screen.getByRole("button", { name: "Открыть" }));
    expect(await screen.findByRole("heading", { name: "Карточка А" })).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(2);
  });
});
