import { fireEvent, render, screen } from "@testing-library/react";
import { Suspense, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* Вперёд — через fetch(): неудачный import() браузер помнит до перезагрузки, и щелчок после обрыва связи не открыл бы
   окно (проверено в Chrome, 28.12.2026; в jsdom такой памяти нет — здесь проверяется, что import() не зовут). */

const file = (name: string, extra: object = {}) => ({ file: `assets/${name}.js`, ...extra });
const MANIFEST = {
  "src/Part.tsx": file("Part-aaaa", { name: "OperationEtk", imports: ["_shared.js", "index.html"] }),
  "src/Scan.tsx": file("Scan-1111", { name: "FulfillmentPage", imports: ["_shared.js", "_scan.js"] }),
  "_scan.js": file("scan-2222", { imports: ["_more.js"] }),
  "_more.js": file("more-3333"),
  "src/Card.tsx": file("Card-4444", { name: "AnalyserCard", imports: ["_card.js"] }),
  "_card.js": file("card-5555"),
  "src/Part-legacy.tsx": file("Part-legacy-bbbb", { name: "OperationEtk", imports: ["_shared-legacy.js"] }),
  "_shared.js": file("shared-cccc", { imports: ["_deep.js"] }),
  "_deep.js": file("deep-dddd", { imports: ["_shared.js"] }),
  "_shared-legacy.js": file("shared-legacy-eeee"),
  "index.html": file("index-ffff", { isEntry: true }),
};

/** Сервер сборки; путь из `lost` один раз обрывается (нет связи), из `gone` — отвечает 404. */
function serve({ lost = [] as string[], gone = [] as string[] } = {}) {
  const asked: string[] = [];
  const drop = new Set(lost);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    asked.push(path);
    if (drop.delete(path)) throw new TypeError("Failed to fetch");
    if (gone.includes(path)) return new Response("Not Found", { status: 404 });
    return new Response(path === "/.vite/manifest.json" ? JSON.stringify(MANIFEST) : "export {}", { status: 200 });
  });
  return asked;
}

/** Список сборки читается один раз на вкладку — в каждом случае вкладка новая. */
const tab = async () => ({ ...(await import("./downloadChunk")), ...(await import("./lazySection")) });

beforeEach(() => { vi.resetModules(); vi.stubEnv("PROD", true); });
afterEach(() => { vi.unstubAllEnvs(); vi.restoreAllMocks(); });

describe("downloadChunk", () => {
  it("fetches the chunk and everything it imports, not the entry the page already runs; the list — once", async () => {
    const asked = serve();
    const { downloadChunk } = await tab();
    await expect(downloadChunk("OperationEtk")).resolves.toBe(true);
    expect([...asked].sort()).toEqual(["/.vite/manifest.json", "/assets/Part-aaaa.js", "/assets/deep-dddd.js", "/assets/shared-cccc.js"]);
    asked.length = 0;
    await downloadChunk("OperationEtk");
    expect(asked).not.toContain("/.vite/manifest.json");
  });

  it("the old bundle fetches its own files", async () => {
    vi.stubEnv("LEGACY", "true");
    const asked = serve();
    const { downloadChunk } = await tab();
    await downloadChunk("OperationEtk");
    expect([...asked].sort()).toEqual(["/.vite/manifest.json", "/assets/Part-legacy-bbbb.js", "/assets/shared-legacy-eeee.js"]);
  });

  it("a name the build does not know: nothing to fetch ahead", async () => {
    const asked = serve();
    const { downloadChunk } = await tab();
    await expect(downloadChunk("Renamed")).resolves.toBe(false);
    expect(asked).toEqual(["/.vite/manifest.json"]);
  });

  it("no list or a file missing — refused, and the next call reads the list again", async () => {
    const asked = serve({ lost: ["/.vite/manifest.json"], gone: ["/assets/deep-dddd.js"] });
    const { downloadChunk } = await tab();
    await expect(downloadChunk("OperationEtk")).rejects.toThrow("Failed to fetch");
    await expect(downloadChunk("OperationEtk")).rejects.toThrow("404 /assets/deep-dddd.js");
    expect(asked.filter((path) => path === "/.vite/manifest.json")).toHaveLength(2);
  });
});

describe("the queue of the fetch ahead", () => {
  /** Ответы приходят, только когда тест их отпустит. */
  function hold() {
    const asked: string[] = [];
    const flying: Array<{ path: string; come: () => void; drop: () => void }> = [];
    let most = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => new Promise<Response>((resolve, reject) => {
      const path = String(input);
      expect(init?.priority).toBe("low");
      asked.push(path);
      const one = { path,
        come: () => { flying.splice(flying.indexOf(one), 1); resolve(new Response(path === "/.vite/manifest.json" ? JSON.stringify(MANIFEST) : "export {}")); },
        drop: () => { flying.splice(flying.indexOf(one), 1); reject(new TypeError("Failed to fetch")); } };
      flying.push(one);
      most = Math.max(most, flying.length);
    }));
    const step = () => new Promise((resolve) => setTimeout(resolve, 0));
    /** Отпускать по одному, пока есть что. */
    const drain = async () => { for (await step(); flying.length; await step()) flying[0].come(); };
    return { asked, flying, step, drain, most: () => most };
  }

  it("never more than two requests at once across the parts; scan sections, then ЭТК, then the rest", async () => {
    const server = hold();
    const { downloadChunk } = await tab();
    // Просят вразнобой: место в очереди даёт aheadChunks.json, а не порядок просьб.
    const all = Promise.all([downloadChunk("AnalyserCard"), downloadChunk("OperationEtk"), downloadChunk("FulfillmentPage")]);
    await server.step();
    expect(server.asked).toEqual(["/.vite/manifest.json"]);  // один на всех
    await server.drain();
    await expect(all).resolves.toEqual([true, true, true]);
    expect(server.most()).toBe(2);
    const order = server.asked.slice(1).map((path) => path.replace(/^\/assets\/|-\w+\.js$/g, ""));
    // Всё, что берёт раздел со сканом (и общее с «ЭТК» — один раз), потом остаток «ЭТК», потом карточка.
    expect(order.slice(0, 5).sort()).toEqual(["Scan", "deep", "more", "scan", "shared"]);
    expect(order.slice(5)).toEqual(["Part", "Card", "card"]);
  });

  it("a lost file frees its place and is asked again the next time", async () => {
    const server = hold();
    const { downloadChunk } = await tab();
    const first = downloadChunk("FulfillmentPage");
    const second = downloadChunk("AnalyserCard");
    await server.step();
    server.flying[0].come();
    await server.step();
    server.flying.find((one) => one.path === "/assets/shared-cccc.js")!.drop();
    await expect(first).rejects.toThrow("Failed to fetch");
    await server.drain();
    await expect(second).resolves.toBe(true);
    server.asked.length = 0;
    const again = downloadChunk("FulfillmentPage");
    await server.drain();
    await expect(again).resolves.toBe(true);
    expect(server.asked).toEqual(["/assets/shared-cccc.js"]);
    expect(server.most()).toBe(2);
  });

  it("a click on a part still waiting in the queue imports at once, without waiting for it", async () => {
    const server = hold();
    const { lazySection } = await tab();
    const scan = lazySection(async () => ({ Window }), (module) => module.Window, "FulfillmentPage");
    const load = vi.fn(async () => ({ Window }));
    const Part = lazySection(load, (module) => module.Window, "OperationEtk");
    void scan.ahead().catch(() => undefined);
    const coming = Part.ahead();
    await server.step();
    expect(load).not.toHaveBeenCalled();
    render(<Opener Part={Part} />);
    fireEvent.click(screen.getByRole("button", { name: "Открыть" }));
    expect(await screen.findByRole("heading", { name: "Окно" })).toBeInTheDocument();
    expect(server.asked).toEqual(["/.vite/manifest.json"]);  // очередь так и стоит
    await server.drain();
    await coming;
    expect(load).toHaveBeenCalledTimes(1);
  });
});

function Window() { return <h1>Окно</h1>; }
function Opener({ Part }: { Part: () => React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return <><button type="button" onClick={() => setOpen(true)}>Открыть</button>
    {open && <Suspense fallback={<p>Загрузка…</p>}><Part /></Suspense>}</>;
}

describe("ahead()", () => {
  it.each([["/assets/Part-aaaa.js"], ["/assets/deep-dddd.js"], ["/.vite/manifest.json"]])(
    "the connection drops on %s: import() is not tried, and the click opens", async (path) => {
      serve({ lost: [path] });
      const { lazySection } = await tab();
      const load = vi.fn(async () => ({ Window }));
      const Part = lazySection(load, (module) => module.Window, "OperationEtk");
      await expect(Part.ahead()).rejects.toThrow("Failed to fetch");
      expect(load).not.toHaveBeenCalled();
      render(<Opener Part={Part} />);
      fireEvent.click(screen.getByRole("button", { name: "Открыть" }));
      expect(await screen.findByRole("heading", { name: "Окно" })).toBeInTheDocument();
      expect(load).toHaveBeenCalledTimes(1);
    });

  it("all the files came: import() once, and the window is on screen with the click", async () => {
    serve();
    const { lazySection } = await tab();
    const load = vi.fn(async () => ({ Window }));
    const Part = lazySection(load, (module) => module.Window, "OperationEtk");
    await Promise.all([Part.ahead(), Part.ahead()]);
    await Part.ahead();
    expect(load).toHaveBeenCalledTimes(1);
    render(<Opener Part={Part} />);
    fireEvent.click(screen.getByRole("button", { name: "Открыть" }));
    expect(screen.getByRole("heading", { name: "Окно" })).toBeInTheDocument();
  });
});
