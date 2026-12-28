import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { lazyParts } from "./test/lazyParts";

// Карточка анализатора слушает сканер, а пока качается её код, окно теряет скан молча: она качается сразу — по ссылке на
// стенд и как только сервер назвал его СИ, не дожидаясь списка оборудования (#1785).
lazyParts.ahead = false;

const asked = vi.hoisted(() => ({ count: 0 }));
vi.mock("./AnalyserCard", () => ({ get AnalyserCard() { asked.count += 1; return () => null; } }));

/** Список оборудования не отвечает вовсе; рабочее место ВАЦ называет СИ `bench` («» — его нет). */
function serve(bench: string) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/production/machines")) return new Promise<Response>(() => {});
    if (path.startsWith("/api/production/vna-bench/state")) return new Response(JSON.stringify({ device: { instrument_number: bench } }),
      { status: 200, headers: { "Content-Type": "application/json" } });
    return new Response("{}", { status: 404 });
  });
}

/** Свежая страница в каждом случае: часть помнит, что уже скачана. */
async function open(address: string, canQuality = true) {
  window.history.replaceState({}, "", address);
  const { MachinesPage } = await import("./MachinesPage");
  expect(asked.count).toBe(0);
  render(<MachinesPage canQuality={canQuality} />);
}

beforeEach(() => { vi.resetModules(); asked.count = 0; });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); });

it.each(["/?section=machines&tab=vna", "/?section=machines&otk_serial=26030095"])("by the link %s — at once, before the list and the bench answer", async (address) => {
  serve("");
  await open(address, false);
  await waitFor(() => expect(asked.count).toBe(1));
});

it("as soon as the server names the bench instrument, the list still on its way", async () => {
  serve("СИ.002");
  await open("/?section=machines");
  await waitFor(() => expect(asked.count).toBe(1));
});

it("no link and no bench: the card is not fetched", async () => {
  serve("");
  await open("/?section=machines");
  await new Promise((resolve) => setTimeout(resolve, 300));
  expect(asked.count).toBe(0);
});
