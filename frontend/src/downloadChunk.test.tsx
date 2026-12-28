import { fireEvent, render, screen } from "@testing-library/react";
import { Suspense, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* Вперёд — через fetch(): неудачный import() браузер помнит до перезагрузки, и щелчок после обрыва связи не открыл бы
   окно (проверено в Chrome, 28.12.2026; в jsdom такой памяти нет — здесь проверяется, что import() не зовут). */

const file = (name: string, extra: object = {}) => ({ file: `assets/${name}.js`, ...extra });
const MANIFEST = {
  "src/Part.tsx": file("Part-aaaa", { name: "OperationEtk", imports: ["_shared.js", "index.html"] }),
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

describe("ahead()", () => {
  function Window() { return <h1>Окно</h1>; }
  function Opener({ Part }: { Part: () => React.ReactNode }) {
    const [open, setOpen] = useState(false);
    return <><button type="button" onClick={() => setOpen(true)}>Открыть</button>
      {open && <Suspense fallback={<p>Загрузка…</p>}><Part /></Suspense>}</>;
  }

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
