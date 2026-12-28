import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Suspense } from "react";
import { beforeAll, expect, it, vi } from "vitest";

// Ленивый редактор жгута грузится долго, когда полный гейт гоняет все наборы параллельно: под нагрузкой
// 10–15 с не хватало (таймауты 12.10.2026), поэтому этому файлу — свой запас.
vi.setConfig({ testTimeout: 45_000 });
import { HarnessEditorLazy } from "./index";
import { createInMemoryHarnessDesignApi, inMemoryEditorPorts } from "./testing/in-memory";

beforeAll(() => {
  // jsdom has neither ResizeObserver nor a 2D canvas; the editor draws nothing here, only the DOM is checked.
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});

// Smoke test of the ported editor running from our code: lazy entry → in-memory adapters → autosave.
it("renders the harness editor and autosaves a placed connector as snapshot v1 into the in-memory store", async () => {
  const api = createInMemoryHarnessDesignApi();
  const { container } = render(<Suspense fallback={<div>Загрузка редактора…</div>}>
    <HarnessEditorLazy projectId="p-1" harnessId="h-1" harnessDesignation="Ж-001" initialView="e4" {...inMemoryEditorPorts({}, api)} />
  </Suspense>);

  await waitFor(() => expect(container.querySelector(".harness-root .he-host")).not.toBeNull(), { timeout: 30_000 });
  expect(screen.queryByText("Загружаем документ жгута…")).toBeNull();

  const catalog = screen.getByRole("region", { name: "Каталог объектов" });
  const toggle = within(catalog).getByRole("button", { name: /Объекты и материалы/ });
  if (toggle.getAttribute("aria-expanded") !== "true") fireEvent.click(toggle);
  fireEvent.click(within(catalog).getByRole("button", { name: "Соединители" }));
  fireEvent.doubleClick(await within(catalog).findByText("Свободный соединитель"));

  await waitFor(() => {
    const stored = api.exportSnapshot("p-1", "h-1");
    expect(stored).not.toBeNull();
    const snapshot = JSON.parse(stored!);
    expect(snapshot).toMatchObject({ harnessId: "h-1", schemaVersion: 1, revision: 1 });
    expect(snapshot.content.connectors).toHaveLength(1);
    expect(snapshot.content.connectors[0].designation).toBe("XS1");
  }, { timeout: 30_000 });

  // Ctrl+Z right after the save removes the connector, and the next autosave stores that (revision 2).
  fireEvent.keyDown(document.body, { key: "z", ctrlKey: true });
  await waitFor(() => {
    const snapshot = JSON.parse(api.exportSnapshot("p-1", "h-1")!);
    expect(snapshot.revision).toBe(2);
    expect(snapshot.content.connectors).toHaveLength(0);
  }, { timeout: 30_000 });

  // The drawing view renders without tripping the editor's error boundary.
  fireEvent.click(screen.getByRole("tab", { name: "Чертёж" }));
  await waitFor(() => expect(screen.getByRole("tab", { name: "Чертёж" }).getAttribute("aria-selected")).toBe("true"));
  expect(screen.queryByText("Редактор не смог отобразить последнее изменение.")).toBeNull();
  expect(screen.queryByText(/Маршрут v2|UML/)).toBeNull();
}, 30_000);

/* Автосохранение ждёт 650 мс: с редактора уходят раньше — разделом меню, «Назад», закрытым окном. */
const placeConnector = async (container: HTMLElement) => {
  await waitFor(() => expect(container.querySelector(".harness-root .he-host")).not.toBeNull(), { timeout: 30_000 });
  await waitFor(() => expect(screen.queryByText("Загружаем документ жгута…")).toBeNull());
  const catalog = screen.getByRole("region", { name: "Каталог объектов" });
  const toggle = within(catalog).getByRole("button", { name: /Объекты и материалы/ });
  if (toggle.getAttribute("aria-expanded") !== "true") fireEvent.click(toggle);
  fireEvent.click(within(catalog).getByRole("button", { name: "Соединители" }));
  fireEvent.doubleClick(await within(catalog).findByText("Свободный соединитель"));
};
const saved = (api: ReturnType<typeof createInMemoryHarnessDesignApi>) => { const json = api.exportSnapshot("p-1", "h-2"); return json ? JSON.parse(json) : null; };
const editor = (api: ReturnType<typeof createInMemoryHarnessDesignApi>, readOnly = false) => <Suspense fallback={<div>Загрузка редактора…</div>}>
  <HarnessEditorLazy projectId="p-1" harnessId="h-2" harnessDesignation="Ж-002" initialView="e4" readOnly={readOnly} {...inMemoryEditorPorts({}, api)} /></Suspense>;

it("ушли раньше автосохранения: правка записана один раз, а открытый тут же редактор читает документ уже с ней", async () => {
  const api = createInMemoryHarnessDesignApi();
  const { container, unmount } = render(editor(api));
  await placeConnector(container);
  expect(saved(api)).toBeNull();  // пауза ещё идёт
  const order: string[] = [];
  const { save, get } = api;
  api.save = async (...args) => { order.push("запись"); await new Promise((done) => setTimeout(done, 50)); const done = await save(...args); order.push("записано"); return done; };
  api.get = async (...args) => { order.push("чтение"); return get(...args); };
  unmount();
  const second = render(editor(api));
  await waitFor(() => expect(saved(api)?.content.connectors).toHaveLength(1));
  await waitFor(() => expect(second.container.querySelector(".harness-root .he-host")).not.toBeNull());
  // Первое чтение — список компонентов из тестового порта; сам документ читают после записи.
  await waitFor(() => expect(order.lastIndexOf("чтение")).toBeGreaterThan(order.indexOf("записано")));
  expect(order.filter((step) => step === "запись")).toHaveLength(1);
  await new Promise((done) => setTimeout(done, 800));
  expect(saved(api).revision).toBe(1);
});

it("правки нет или документ только для чтения — при уходе не пишется ничего", async () => {
  for (const readOnly of [false, true]) {
    const api = createInMemoryHarnessDesignApi();
    const save = vi.spyOn(api, "save");
    const { container, unmount } = render(editor(api, readOnly));
    await waitFor(() => expect(container.querySelector(".harness-root .he-host")).not.toBeNull(), { timeout: 30_000 });
    await waitFor(() => expect(screen.queryByText("Загружаем документ жгута…")).toBeNull());
    unmount();
    await new Promise((done) => setTimeout(done, 50));
    expect(save).not.toHaveBeenCalled();
  }
});
