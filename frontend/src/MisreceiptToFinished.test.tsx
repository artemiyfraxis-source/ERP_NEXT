import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MisreceiptToFinishedWindow } from "./MisreceiptToFinished";

const LOT = { id: "l1", version: 2, grn: "PPM.26.000148", package: "", warehouse: "ЦАР", storage_location: "12C7", article: "U.FL-R-SMT-1(10)",
  maker_article: "", name: "Разъём U.FL", series: "0921039", unit: "шт", balance: "300", reserved: "0", available: "300", hold: "" };
const SECOND = { ...LOT, id: "l2", version: 1, grn: "PPM.26.000149", series: "1105045-0820-01", balance: "550", available: "550" };
const HELD = { ...LOT, id: "l3", grn: "PPM.26.000150", series: "", hold: "Партия PPM.26.000150: в карантине ОТК — сначала решение ОТК" };
const GOOD = { id: "g1", version: 4, project: "35К.М.35", item_index: "КБ1", name: "Кабельная сборка U.FL", article: "", unit: "шт",
  ordered: "350", accepted: "0", waiting: "350" };
const CONVERSION = { id: "m1", version: 1, act_grn: "FRX.26.000040", project: "35К.М.35", item_index: "КБ1", unit: "шт", quantity: "350",
  lot_quantity: "300", lots: 2, created_at: "2026-12-08T07:00:00Z", actor: "Кладовщик", reason: "r", undone_at: null, undo_reason: null };
const DONE = { id: "m1", version: 1, act_id: "a1", grn: "FRX.26.000040", quantity: "350", project: "35К.М.35", item_index: "КБ1", replayed: false };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let calls: Array<{ url: string; method: string; body: Record<string, unknown> | undefined; headers: Record<string, string> }> = [];
let conversions: unknown[] = [];
let lot = LOT;
let good = GOOD;
let rights = { can_convert: true, can_undo: true };
let convertAnswers: Array<Response | Promise<Response>> = [];
let undoAnswers: Response[] = [];
let windowFails = false;

beforeEach(() => {
  calls = []; conversions = []; lot = LOT; good = GOOD; rights = { can_convert: true, can_undo: true };
  convertAnswers = []; undoAnswers = []; windowFails = false;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined, headers: Object.fromEntries(new Headers(init?.headers).entries()) });
    if (url.startsWith("/api/stock/to-finished/lots/l1")) {
      if (windowFails) return json({ detail: "Складская партия не найдена" }, 404);
      const project = new URL(url, "http://x").searchParams.get("project");
      return json({ lot, siblings: [SECOND, HELD], conversions, projects: ["35К.М.35", "708К."], goods: project === "35К.М.35" ? [good] : [], ...rights });
    }
    if (url === "/api/stock/to-finished" && method === "POST") return convertAnswers.shift() ?? json(DONE);
    if (url === "/api/stock/to-finished/m1/undo") return undoAnswers.shift() ?? json({ ...DONE, version: 2, undone: true });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const posts = () => calls.filter((call) => call.url === "/api/stock/to-finished" && call.method === "POST");
const reads = () => calls.filter((call) => call.url.startsWith("/api/stock/to-finished/lots/"));

async function open(projectText = "35К.М.35") {
  const changed = vi.fn(), close = vi.fn();
  render(<MisreceiptToFinishedWindow lotId="l1" close={close} onChanged={changed} />);
  await screen.findByRole("table", { name: "Партии для перевода" });
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: projectText } });
  await waitFor(() => expect(screen.getByLabelText("КБ")).not.toBeDisabled());
  expect(screen.getByLabelText("КБ")).toHaveValue("");  // chosen explicitly, even the only one
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "g1" } });
  return { changed, close };
}

describe("окно «В готовую продукцию»", () => {
  it("показывает в числах, что спишется и что примет КБ, и шлёт партии с версиями и ключом повтора", async () => {
    const { changed } = await open();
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
    convertAnswers = [json({ detail: "Партия PPM.26.000148: 5 шт в резерве (комплектация или «Со склада») — сначала снимите резерв" }, 422)];
    fireEvent.click(screen.getByRole("button", { name: /Перевести 300\sшт в ГП/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("в резерве");
  });

  it("после 409 обновляет окно, оставляет набранное и тот же ключ повтора; 422 — тоже тот же ключ", async () => {
    await open();
    fireEvent.change(screen.getByLabelText("Количество PPM.26.000148"), { target: { value: "120" } });
    fireEvent.change(screen.getByLabelText("Примечание"), { target: { value: "УПД как на материал" } });
    convertAnswers = [json({ detail: "Партия PPM.26.000148 изменилась после загрузки окна — обновите его", code: "stale" }, 409)];
    const before = reads().length;
    lot = { ...LOT, version: 3 };
    fireEvent.click(screen.getByRole("button", { name: /Перевести 120\sшт в ГП/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Данные изменились — окно обновлено, проверьте и повторите");
    await waitFor(() => expect(reads().length).toBeGreaterThan(before));
    expect(screen.getByLabelText("Количество PPM.26.000148")).toHaveValue("120");
    expect(screen.getByLabelText("Примечание")).toHaveValue("УПД как на материал");
    expect(screen.getByLabelText("КБ")).toHaveValue("g1");
    convertAnswers = [json({ detail: "Партия PPM.26.000148: остаток 100 шт, а переводите 120" }, 422)];
    fireEvent.click(screen.getByRole("button", { name: /Перевести 120\sшт в ГП/ }));
    await waitFor(() => expect(posts()).toHaveLength(2));
    fireEvent.click(await screen.findByRole("button", { name: /Перевести 120\sшт в ГП/ }));
    await waitFor(() => expect(posts()).toHaveLength(3));
    const [first, second, third] = posts();
    expect(new Set([first, second, third].map((call) => call.headers["idempotency-key"])).size).toBe(1);
    expect((second.body?.lots as Array<{ version: number }>)[0].version).toBe(3);  // the reloaded version goes out
  });

  it("двойной щелчок по «Перевести» шлёт один запрос, Esc во время отправки окно не закрывает", async () => {
    const { close } = await open();
    let answer: (value: Response) => void = () => undefined;
    convertAnswers = [new Promise<Response>((resolve) => { answer = resolve; })];
    const button = screen.getByRole("button", { name: /Перевести 300\sшт в ГП/ });
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.keyDown(screen.getByRole("dialog", { name: "В готовую продукцию" }), { key: "Escape" });
    expect(close).not.toHaveBeenCalled();
    answer(json(DONE));
    expect(await screen.findByText(/Переведено в готовую продукцию/)).toBeInTheDocument();
    expect(posts()).toHaveLength(1);
  });

  it("количество: запятая уходит точкой, больше 6 знаков после запятой — нельзя", async () => {
    await open();
    fireEvent.change(screen.getByLabelText("Количество PPM.26.000148"), { target: { value: "0,0000001" } });
    expect(screen.getByText(/PPM.26.000148: укажите число, не больше 6 знаков после запятой/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /в ГП/ })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Количество PPM.26.000148"), { target: { value: "12,5" } });
    fireEvent.click(screen.getByRole("button", { name: /Перевести 12,5\sшт в ГП/ }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect((posts()[0].body?.lots as Array<{ quantity: string }>)[0].quantity).toBe("12.5");
    await screen.findByText(/Переведено в готовую продукцию/);
    // The success clears the ticks; the reload ticks the lot again because the mock still has it available.
    await waitFor(() => expect(screen.getByLabelText("Перевести PPM.26.000148")).toBeChecked());
    fireEvent.change(screen.getByLabelText("Количество PPM.26.000148"), { target: { value: "5." } });
    fireEvent.click(screen.getByRole("button", { name: /Перевести 5\sшт в ГП/ }));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect((posts()[1].body?.lots as Array<{ quantity: string }>)[0].quantity).toBe("5");  // no trailing separator
  });

  it("предупреждает, когда изделие партии называется иначе, чем КБ, но перевод не запрещает", async () => {
    await open();
    expect(screen.getByText(/Партия называется «Разъём U.FL», а КБ — «Кабельная сборка U.FL»: перевод разрешён/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Перевести 300\sшт в ГП/ })).not.toBeDisabled();
  });

  it("то же изделие по артикулу КБ — без предупреждения; проект находится без учёта регистра и пробелов", async () => {
    good = { ...GOOD, article: "U.FL-R-SMT-1(10)" };
    await open(" 35к.м.35 ");
    expect(screen.queryByText(/перевод разрешён/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "999К.1" } });
    expect(screen.getByText("проект не найден среди тех, чьи КБ ждут штук")).toBeInTheDocument();
    expect(screen.getByLabelText("КБ")).toBeDisabled();
  });

  it("партию без свободного остатка сразу не отмечает", async () => {
    lot = { ...LOT, available: "0", balance: "0" };
    render(<MisreceiptToFinishedWindow lotId="l1" close={vi.fn()} onChanged={vi.fn()} />);
    await screen.findByRole("table", { name: "Партии для перевода" });
    expect(screen.getByLabelText("Перевести PPM.26.000148")).not.toBeChecked();
    expect(within(screen.getByLabelText("Что произойдёт")).getByText("отметьте партии")).toBeInTheDocument();
  });

  it("окно не загрузилось — ошибка словами, без вечной «Загрузки…»", async () => {
    windowFails = true;
    render(<MisreceiptToFinishedWindow lotId="l1" close={vi.fn()} onChanged={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Складская партия не найдена");
    expect(screen.queryByText("Загрузка…")).not.toBeInTheDocument();
  });

  it("отменяет прежний перевод только руководитель и только с причиной; 409 отмены обновляет окно", async () => {
    conversions = [CONVERSION];
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Отменить перевод…" }));
    const confirm = screen.getByRole("button", { name: /Отменить перевод · вернуть 350\sшт/ });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Причина отмены"), { target: { value: "не та КБ" } });
    undoAnswers = [json({ detail: "Перевод изменился после загрузки окна — обновите его", code: "stale" }, 409)];
    const before = reads().length;
    fireEvent.click(confirm);
    expect(await screen.findByRole("alert")).toHaveTextContent("Данные изменились — окно обновлено");
    await waitFor(() => expect(reads().length).toBeGreaterThan(before));
    fireEvent.click(screen.getByRole("button", { name: /Отменить перевод · вернуть 350\sшт/ }));
    expect(await screen.findByText(/Перевод отменён: акт FRX.26.000040, 350\sшт вернулись на партии/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(calls.filter((call) => call.url.endsWith("/undo")).map((call) => call.body)).toEqual([
      { version: 1, reason: "не та КБ" }, { version: 1, reason: "не та КБ" }]);
  });

  it("отказ отмены по делу (409 без code) — свой текст, без «данные изменились» и без перезагрузки", async () => {
    conversions = [CONVERSION];
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Отменить перевод…" }));
    fireEvent.change(screen.getByLabelText("Причина отмены"), { target: { value: "не та КБ" } });
    undoAnswers = [json({ detail: "FRX.26.000040: часть штук акта уже откачена — отмена перевода невозможна" }, 409)];
    const before = reads().length;
    fireEvent.click(screen.getByRole("button", { name: /Отменить перевод · вернуть 350\sшт/ }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("часть штук акта уже откачена");
    expect(alert).not.toHaveTextContent("Данные изменились");
    expect(reads().length).toBe(before);
  });

  it("кладовщик видит, что отменить может руководитель, кнопки отмены у него нет", async () => {
    conversions = [CONVERSION];
    rights = { can_convert: true, can_undo: false };
    await open();
    expect(screen.getByText("Отменить перевод может руководитель")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отменить перевод…" })).not.toBeInTheDocument();
  });

  it("повтор после отмены показывает, что перевод отменён", async () => {
    convertAnswers = [json({ ...DONE, version: 2, replayed: true, undone: true })];
    await open();
    fireEvent.click(screen.getByRole("button", { name: /Перевести 300\sшт в ГП/ }));
    expect(await screen.findByText(/Этот перевод уже был сделан и отменён: акт FRX.26.000040/)).toBeInTheDocument();
  });
});
