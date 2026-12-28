import { act, fireEvent, render, screen } from "@testing-library/react";
import { Suspense, useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { lazySection } from "./lazySection";

function Page({ title }: { title: string }) {
  const [text, setText] = useState("");
  return <><h1>{title}</h1><input aria-label="Поле" value={text} onChange={(event) => setText(event.target.value)} /></>;
}
const chunk = { Page };
const frame = (node: React.ReactNode) => <Suspense fallback={<p className="empty">Загрузка…</p>}>{node}</Suspense>;

describe("lazySection", () => {
  it("«Загрузка…» until the chunk comes; a re-render after it keeps what is typed", async () => {
    let arrive: (module: typeof chunk) => void = () => {};
    const load = vi.fn(() => new Promise<typeof chunk>((resolve) => { arrive = resolve; }));
    const Section = lazySection(load, (module) => module.Page);
    expect(load).not.toHaveBeenCalled();
    const view = render(frame(<Section title="Склад" />));
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
    await act(async () => { arrive(chunk); });
    fireEvent.change(await screen.findByLabelText("Поле"), { target: { value: "12" } });
    view.rerender(frame(<Section title="Склад и ещё" />));
    expect(screen.getByRole("heading")).toHaveTextContent("Склад и ещё");
    expect(screen.getByLabelText("Поле")).toHaveValue("12");
  });

  it("fetched ahead, it is on screen with the same render — a scan right after opening is heard", async () => {
    const Section = lazySection(async () => chunk, (module) => module.Page);
    await Section.preload();
    render(frame(<Section title="Комплектация" />));
    expect(screen.getByRole("heading")).toHaveTextContent("Комплектация");
    expect(screen.queryByText("Загрузка…")).toBeNull();
  });

  it("React does not remember a failed preload(): opening the section calls load() again (the browser does — see ahead())", async () => {
    const load = vi.fn<() => Promise<typeof chunk>>().mockRejectedValueOnce(new TypeError("Failed to fetch")).mockResolvedValue(chunk);
    const Section = lazySection(load, (module) => module.Page);
    await expect(Section.preload()).rejects.toThrow("Failed to fetch");
    render(frame(<Section title="Приёмка" />));
    expect(await screen.findByRole("heading")).toHaveTextContent("Приёмка");
    expect(load).toHaveBeenCalledTimes(2);
  });
});
