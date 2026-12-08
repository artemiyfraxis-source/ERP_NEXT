import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MisreceiptToFinishedWindow } from "./MisreceiptToFinished";

const LOT = { id: "l1", version: 2, grn: "PPM.26.000148", package: "", warehouse: "ЦАР", storage_location: "12C7", article: "U.FL-R-SMT-1(10)",
  name: "Разъём U.FL", series: "0921039", unit: "шт", balance: "300", reserved: "0", available: "300", hold: "" };
const SECOND = { ...LOT, id: "l2", version: 1, grn: "PPM.26.000149", series: "1105045-0820-01", balance: "550", available: "550" };
const HELD = { ...LOT, id: "l3", grn: "PPM.26.000150", series: "", hold: "Партия PPM.26.000150: в карантине ОТК — сначала решение ОТК" };
const GOOD = { id: "g1", version: 4, project: "35К.М.35", item_index: "КБ1", name: "Кабельная сборка U.FL", unit: "шт",
  ordered: "350", accepted: "0", waiting: "350" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let calls: Array<{ url: string; method: string; body: Record<string, unknown> | undefined; headers: Record<string, string> }> = [];
let conversions: unknown[] = [];
let convertAnswer: Response | null = null;

beforeEach(() => {
  calls = []; conversions = []; convertAnswer = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined, headers: Object.fromEntries(new Headers(init?.headers).entries()) });
    if (url.startsWith("/api/stock/to-finished/lots/l1")) {
      const project = new URL(url, "http://x").searchParams.get("project");
      return json({ lot: LOT, siblings: [SECOND, HELD], conversions, projects: ["35К.М.35", "708К."], goods: project === "35К.М.35" ? [GOOD] : [] });
    }
    if (url === "/api/stock/to-finished" && method === "POST") return convertAnswer ?? json({ id: "m1", version: 1, act_id: "a1", grn: "FRX.26.000040",
      quantity: "350", project: "35К.М.35", item_index: "КБ1", replayed: false });
    if (url === "/api/stock/to-finished/m1/undo") return json({ id: "m1", version: 2, act_id: "a1", grn: "FRX.26.000040", quantity: "350",
      project: "35К.М.35", item_index: "КБ1", replayed: false });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const posts = () => calls.filter((call) => call.url === "/api/stock/to-finished" && call.method === "POST");

async function open() {
  const changed = vi.fn();
  render(<MisreceiptToFinishedWindow lotId="l1" close={vi.fn()} onChanged={changed} />);
  await screen.findByRole("table", { name: "Партии для перевода" });
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "35К.М.35" } });
  await waitFor(() => expect(screen.getByLabelText("КБ")).not.toBeDisabled());
  expect(screen.getByLabelText("КБ")).toHaveValue("");  // chosen explicitly, even the only one
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "g1" } });
  return changed;
}

describe("окно «В готовую продукцию»", () => {
  it("показывает в числах, что спишется и что примет КБ, и шлёт партии с версиями и ключом повтора", async () => {
    const changed = await open();
    fireEvent.click(screen.getByLabelText("Перевести PPM.26.000149"));
    fireEvent.change(screen.getByLabelText("Количество PPM.26.000149"), { target: { value: "50" } });
    const plan = screen.getByLabelText("Что произойдёт");
    expect(within(plan).getByText(/350\sшт с 2 партий: PPM.26.000148 — 300, PPM.26.000149 — 50/)).toBeInTheDocument();
    expect(within(plan).getByText(/35К.М.35 КБ1: 350\sшт одним новым актом/)).toBeInTheDocument();
    expect(within(plan).getByText(/350 → 0\sшт/)).toBeInTheDocument();
    expect(screen.getByLabelText("Перевести PPM.26.000150")).toBeDisabled();
    expect(screen.getByText(/в карантине ОТК/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Перевести 350\sшт в ГП/ }));
    expect(await screen.findByText(/Переведено в готовую продукцию: 350\sшт → 35К.М.35 КБ1, акт FRX.26.000040/)).toBeInTheDocument();
    const [post] = posts();
    expect(post.body).toEqual({ good_id: "g1", good_version: 4, note: "", lots: [
      { lot_id: "l1", version: 2, quantity: "300" }, { lot_id: "l2", version: 1, quantity: "50" }] });
    expect(post.headers["idempotency-key"]).toMatch(/[0-9a-f-]{36}/);
    // The list refreshes when the window closes: a lot written off whole would drop out and take the window with it.
    expect(changed).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByRole("button", { name: "Закрыть" })[0]);
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("не даёт перевести больше, чем КБ ждёт, и показывает отказ сервера словами", async () => {
    await open();
    fireEvent.click(screen.getByLabelText("Перевести PPM.26.000149"));
    expect(screen.getByText(/КБ1 ждёт ещё 350\sшт — уменьшите количество/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Перевести 850\sшт в ГП/ })).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Перевести PPM.26.000149"));
    convertAnswer = json({ detail: "Партия PPM.26.000148: 5 шт в резерве (комплектация или «Со склада») — сначала снимите резерв" }, 422);
    fireEvent.click(screen.getByRole("button", { name: /Перевести 300\sшт в ГП/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("в резерве");
  });

  it("отменяет прежний перевод только с причиной", async () => {
    conversions = [{ id: "m1", version: 1, act_grn: "FRX.26.000040", project: "35К.М.35", item_index: "КБ1", unit: "шт", quantity: "350",
      lot_quantity: "300", lots: 2, created_at: "2026-12-08T07:00:00Z", actor: "Кладовщик", reason: "r", undone_at: null, undo_reason: null }];
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Отменить перевод…" }));
    const confirm = screen.getByRole("button", { name: /Отменить перевод · вернуть 350\sшт/ });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Причина отмены"), { target: { value: "не та КБ" } });
    fireEvent.click(confirm);
    expect(await screen.findByText(/Перевод отменён: акт FRX.26.000040, 350\sшт вернулись на партии/)).toBeInTheDocument();
    expect(calls.find((call) => call.url.endsWith("/undo"))?.body).toEqual({ version: 1, reason: "не та КБ" });
  });
});
