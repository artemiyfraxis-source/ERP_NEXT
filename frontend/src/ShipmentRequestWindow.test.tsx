import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ShipmentRequestWindow } from "./ShipmentRequestWindow";

const good = (id: string, index: string, ordered: string, sent: string, remaining: string, article: string) => ({
  id, version: 1, project: "394К.10", item_index: index, customer: "АО ДИАКОН-ДС", article, name: `Сборка ${index}`, ordered, unit: "шт",
  accepted: remaining, shipped: "0", remaining, sent, before_erp: "0", received_at: null, grn: null, note: "",
});
const goods = [good("g1", "КБ1", "100", "40", "60", "A1"), good("g2", "КБ2", "80", "0", "0", "A2"), good("g3", "КБ3", "40", "0", "0", "A3"),
  { ...good("g4", "КБ1", "10", "0", "10", "B1"), project: "500К.1", in_shipments: "15" },
  { ...good("g5", "КБ1", "30", "0", "0", "C"), project: "700К.1" }, { ...good("g6", "КБ2", "30", "0", "0", "C"), project: "700К.1" },
  { ...good("g7", "КБ1", "40", "0", "40", "M1"), project: "800К.1", unit: "м" }];
const lot = (id: string, grn: string, free: string) => ({ id, grn, origin: "stock", origin_text: "на склад, без заказа", article: "A2", name: "Сборка", unit: "шт", quantity: free, free, location: "", reason: "" });
let posts: Array<{ headers: Headers; body: Record<string, unknown> }>;
let refusal: string | null;
let created: Record<string, unknown>;

beforeEach(() => {
  posts = []; refusal = null; created = { shipment: {} };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
    if (init?.method === "POST") {
      posts.push({ headers: new Headers(init.headers), body: JSON.parse(String(init.body)) });
      return refusal ? json({ detail: refusal }, 422) : json(created);
    }
    if (url.includes("/stock-lots")) return json({ lots: url.includes("article=C") ? [{ ...lot("c1", "FRX.26.000009", "5"), article: "C" }] : url.includes("article=A2") ? [lot("l1", "FRX.26.000032", "50"), lot("l2", "FRX.26.000031", "20")] : [] });
    if (url.includes("/project-addressees")) return json({ addressees: [{ project: "394К.10", receiver: "ООО", contact: "Орлова М.", phone: "+7 495", shipping_point: "Москва", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" }] });
    if (url.includes("/goods")) return json({ goods });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function pick(value: string) {
  const project = await screen.findByLabelText(/Проект \/ заказчик/);
  await waitFor(() => expect(document.querySelectorAll("#ship-request-projects option").length).toBeGreaterThan(0));
  fireEvent.change(project, { target: { value } });
}
async function open(print?: (grn: string) => void) {
  render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} onPrintLabel={print} />);
  await pick("394К.10");
  await screen.findByText("Сборка КБ2");
}
const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("takes one project: the picker lists projects and the table shows only its KB, prefilled from the card", async () => {
  await open();
  expect(screen.queryAllByRole("row").some((row) => row.textContent?.includes("B1"))).toBe(false);
  await waitFor(() => expect((screen.getByLabelText("Тип УПД") as HTMLSelectElement).value).toBe("ЭДО"));
  expect((screen.getByLabelText("Перевозчик") as HTMLSelectElement).value).toBe("СДЭК");
  expect(screen.getByLabelText("Способ доставки").querySelector("option")!.textContent).toBe("из карточки проекта");
  expect([...screen.getByLabelText("Тип УПД").querySelectorAll("option")].map((option) => option.textContent)).toEqual(["из карточки проекта", "ЭДО", "Бумажный"]);
});

it("shows the stock-without-order block only for a shortage, defaults to min(free, shortage) and shows the shortfall summary", async () => {
  await open();
  expect(screen.queryByText(/Есть на складе без заказа/)).toBeNull();
  fill("Отгрузить КБ1", "60"); fill("Отгрузить КБ2", "80");
  await screen.findByText("FRX.26.000032");
  expect(screen.getByText("есть на складе — наберём и выпустим PL и DN")).toBeTruthy();
  expect(screen.getByText("на складе нет — ниже есть 70 без заказа, наберём 70, не хватает 10")).toBeTruthy();
  expect(screen.getByText("на складе нет")).toBeTruthy();  // КБ3 никто не запускал: «в работе в цехе» сказать не с чего
  expect(document.body.textContent).not.toContain("в работе в цехе");
  expect((screen.getByLabelText("Взять в КБ2 из FRX.26.000032") as HTMLInputElement).value).toBe("50");
  expect((screen.getByLabelText("Взять в КБ2 из FRX.26.000031") as HTMLInputElement).value).toBe("20");
  fill("Срок отгрузки", "2026-12-12");
  await waitFor(() => expect(screen.getByLabelText("Перевозчик")).toBeTruthy());
  expect(screen.getByText(/КБ1 60 шт · КБ2 70 из 80 шт \(со склада без заказа; 10 шт не хватает\) · срок 12\.12 · СДЭК · ЭДО/)).toBeTruthy();
});

it("sends lines with stock_lots under one Idempotency-Key, reuses it for a retry and renews it after an edit", async () => {
  refusal = "Свободно меньше, чем запрошено";
  await open();
  fill("Отгрузить КБ2", "80");
  await screen.findByText("FRX.26.000032");
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  await screen.findByText("Свободно меньше, чем запрошено");
  expect(posts[0].body.lines).toEqual([{ good_id: "g2", quantity: "80" }]);
  expect(posts[0].body.stock_lots).toEqual([{ lot_id: "l1", good_id: "g2", quantity: "50" }, { lot_id: "l2", good_id: "g2", quantity: "20" }]);
  const key = posts[0].headers.get("Idempotency-Key");
  expect(key).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].headers.get("Idempotency-Key")).toBe(key);
  fill("Взять в КБ2 из FRX.26.000031", "10");
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  await waitFor(() => expect(posts).toHaveLength(3));
  expect(posts[2].headers.get("Idempotency-Key")).not.toBe(key);
  expect(posts[2].body.stock_lots).toEqual([{ lot_id: "l1", good_id: "g2", quantity: "50" }, { lot_id: "l2", good_id: "g2", quantity: "10" }]);
});

it("blocks taking more than free and unchecked lots are not sent; the label link prints", async () => {
  const print = vi.fn();
  await open(print);
  fill("Отгрузить КБ2", "80");
  await screen.findByText("FRX.26.000032");
  fill("Взять в КБ2 из FRX.26.000032", "60");
  expect((screen.getByRole("button", { name: /^Создать заявку/ }) as HTMLButtonElement).disabled).toBe(true);
  fill("Взять в КБ2 из FRX.26.000032", "50");
  fireEvent.click(screen.getByLabelText("Взять FRX.26.000031"));
  fireEvent.click(screen.getByRole("button", { name: "FRX.26.000032" }));
  expect(print).toHaveBeenCalledWith("FRX.26.000032");
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.stock_lots).toEqual([{ lot_id: "l1", good_id: "g2", quantity: "50" }]);
});

it("shares each lot's free pieces across KB rows: the second KB with the same article does not prefill the same pieces", async () => {
  render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} />);
  await pick("700К.1");
  await screen.findByText("Сборка КБ2");
  fill("Отгрузить КБ1", "5"); fill("Отгрузить КБ2", "5");
  await waitFor(() => expect(screen.getAllByText("FRX.26.000009")).toHaveLength(2));
  expect((screen.getByLabelText("Взять в КБ1 из FRX.26.000009") as HTMLInputElement).value).toBe("5");
  const second = screen.getAllByLabelText("Взять FRX.26.000009")[1] as HTMLInputElement;
  expect(second.checked).toBe(false);
  fireEvent.click(second);
  fill("Взять в КБ2 из FRX.26.000009", "3");
  expect(screen.getByText("свободно только 0")).toBeTruthy();
  expect((screen.getByRole("button", { name: /^Создать заявку/ }) as HTMLButtonElement).disabled).toBe(true);
});

it("treats an emptied lot input as zero with a visible hint", async () => {
  await open();
  fill("Отгрузить КБ2", "80");
  await screen.findByText("FRX.26.000032");
  fill("Взять в КБ2 из FRX.26.000032", "");
  expect(screen.getByText("впишите количество или снимите галочку")).toBeTruthy();
  expect((screen.getByRole("button", { name: /^Создать заявку/ }) as HTMLButtonElement).disabled).toBe(true);
});

it("does not overwrite a header field edited before the project card arrived", async () => {
  render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} />);
  await pick("394К.10");
  fireEvent.change(screen.getByPlaceholderText("ФИО, кому передать груз"), { target: { value: "Иванов" } });
  await waitFor(() => expect((screen.getByLabelText("Тип УПД") as HTMLSelectElement).value).toBe("ЭДО"));
  expect((screen.getByPlaceholderText("ФИО, кому передать груз") as HTMLInputElement).value).toBe("Иванов");
  expect((screen.getByPlaceholderText("как в документах") as HTMLInputElement).value).toBe("ООО");
});

it("refuses «Доставка ТК» without a carrier inline and sends nothing", async () => {
  await open();
  await waitFor(() => expect((screen.getByLabelText("Перевозчик") as HTMLSelectElement).value).toBe("СДЭК"));
  fireEvent.change(screen.getByLabelText("Перевозчик"), { target: { value: "" } });
  fill("Отгрузить КБ1", "10");
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  expect(await screen.findByText("выберите ТК")).toBeTruthy();
  expect(posts).toHaveLength(0);
});

it("asks before closing a filled request on Esc and keeps it on «Вернуться к заявке»", async () => {
  await open();
  fill("Отгрузить КБ1", "10");
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(await screen.findByRole("dialog", { name: "Несохранённая заявка на отгрузку" })).toBeTruthy();
  expect(screen.getByRole("dialog", { name: "Заявка на отгрузку" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к заявке" }));
  expect(screen.queryByRole("dialog", { name: "Несохранённая заявка на отгрузку" })).toBeNull();
  expect(screen.getByRole("dialog", { name: "Заявка на отгрузку" })).toBeTruthy();
});

it("closes an untouched request opened from a project card on Esc without asking, and asks after an edit", async () => {
  const closed = vi.fn();
  render(<ShipmentRequestWindow close={closed} reload={vi.fn()} initialProject="394К.10" />);
  await screen.findByText("Сборка КБ2");
  await waitFor(() => expect((screen.getByLabelText("Тип УПД") as HTMLSelectElement).value).toBe("ЭДО"));
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Несохранённая заявка на отгрузку" })).toBeNull();
  expect(closed).toHaveBeenCalled();
});

it("asks when a request opened from a project card is edited", async () => {
  const closed = vi.fn();
  render(<ShipmentRequestWindow close={closed} reload={vi.fn()} initialProject="394К.10" />);
  await screen.findByText("Сборка КБ2");
  fill("Отгрузить КБ1", "10");
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(await screen.findByRole("dialog", { name: "Несохранённая заявка на отгрузку" })).toBeTruthy();
  expect(closed).not.toHaveBeenCalled();
});

it("keeps a quantity typed the moment the rows appear: the reset for the chosen project does not wipe it", async () => {
  // Без findBy*: его хвостовой setTimeout(0) иногда пропускает эффекты React вперёд — гонку ловит только ввод сразу после отрисовки.
  const environment = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  const before = environment.IS_REACT_ACT_ENVIRONMENT;
  environment.IS_REACT_ACT_ENVIRONMENT = false;
  try {
    const typedAtOnce = new Promise<void>((resolve) => {
      const observer = new MutationObserver(() => {
        if (!screen.queryByLabelText("Отгрузить КБ1")) return;
        observer.disconnect();
        fill("Отгрузить КБ1", "10");
        resolve();
      });
      observer.observe(document.body, { childList: true, subtree: true });
    });
    render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} initialProject="394К.10" />);
    await typedAtOnce;
  } finally { environment.IS_REACT_ACT_ENVIRONMENT = before; }
  await waitFor(() => expect((screen.getByLabelText("Тип УПД") as HTMLSelectElement).value).toBe("ЭДО"));
  expect((screen.getByLabelText("Отгрузить КБ1") as HTMLInputElement).value).toBe("10");
});

const create = () => screen.getByRole("button", { name: /^Создать заявку/ }) as HTMLButtonElement;

it("reads a typed quantity through parseDecimal: «1,5» is never 15; pieces must be whole, bad text and «0» are refused under the field", async () => {
  await open();
  for (const [typed, message] of [["1,5", "штуки — только целым числом"], ["1.5", "штуки — только целым числом"], ["1 000,5", "штуки — только целым числом"],
    ["abc", "введите число, например 12 или 12,5"], ["-1", "количество должно быть больше 0"], ["0", "количество должно быть больше 0"]] as const) {
    fill("Отгрузить КБ1", typed);
    expect((screen.getByLabelText("Отгрузить КБ1") as HTMLInputElement).value).toBe(typed);
    expect(screen.getByText(message)).toBeTruthy();
    expect(create().disabled).toBe(true);
  }
  fill("Отгрузить КБ1", "1,");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(create());
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.lines).toEqual([{ good_id: "g1", quantity: "1" }]);
});

it("a quantity in metres with a comma is sent as a decimal, not as ten times more", async () => {
  render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} />);
  await pick("800К.1");
  await screen.findByText("Сборка КБ1");
  fill("Отгрузить КБ1", "2,5");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(create());
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body.lines).toEqual([{ good_id: "g7", quantity: "2.5" }]);
});

it("«1,5» шт из запаса без заказа — отказ под полем и в заявку не уходит; сводка не включает строку с отказом; шапка закрывается крестиком", async () => {
  await open();
  fill("Отгрузить КБ2", "80");
  await screen.findByText("FRX.26.000032");
  fill("Взять в КБ2 из FRX.26.000032", "1,5");
  expect(screen.getAllByText("штуки — только целым числом").length).toBeGreaterThan(0);
  expect(create().disabled).toBe(true);
  fill("Отгрузить КБ1", "1,5");
  expect(screen.getByText(/КБ2 /, { selector: ".ship-req-summary" })).toBeTruthy();
  expect(screen.getByLabelText("Отгрузить КБ1")).toHaveProperty("value", "1,5");
  expect(document.querySelector(".ship-req-summary")?.textContent).not.toContain("КБ1 1,5");
  expect(screen.getByRole("button", { name: "Закрыть окно" })).toBeTruthy();
  expect(create().textContent).toBe("Создать заявку на 1 поз.");
});

it("asks in an ERP window when the request is above the order remainder and repeats it with the confirmation", async () => {
  const base = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).getMockImplementation() as (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
  let first = true;
  (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST" && first) {
      first = false; posts.push({ headers: new Headers(init.headers), body: JSON.parse(String(init.body)) });
      return new Response(JSON.stringify({ detail: "394К.10 КБ1: в заказе 100, к отгрузке осталось 60, в заявке 999 — больше заказа", kind: "beyond_order", remainder: "60", requested: "999",
        rows: [{ good_id: "g1", project: "394К.10", item_index: "КБ1", ordered: "100", remainder: "60", requested: "999" }] }), { status: 409 });
    }
    return base(input, init);
  });
  await open();
  fill("Отгрузить КБ1", "999");
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  const dialog = await screen.findByRole("dialog", { name: "Больше заказа" });
  expect(dialog.textContent).toMatch(/394К\.10 · КБ1/);
  expect(screen.queryByText(/Подтвердите, если так и нужно/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Отгрузить больше заказа" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[0].body.confirm_beyond_order).toBeUndefined();
  expect(posts[1].body.confirm_beyond_order).toBe(true);
});

it("«Вернуться» leaves the request as typed and sends nothing", async () => {
  const base = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).getMockImplementation() as (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
  (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts.push({ headers: new Headers(init.headers), body: JSON.parse(String(init.body)) });
      return new Response(JSON.stringify({ detail: "x", kind: "beyond_order", rows: [{ good_id: "g1", project: "394К.10", item_index: "КБ1", ordered: "100", remainder: "60", requested: "999" }] }), { status: 409 });
    }
    return base(input, init);
  });
  await open();
  fill("Отгрузить КБ1", "999");
  fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
  await screen.findByRole("dialog", { name: "Больше заказа" });
  fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Больше заказа" })).toBeNull());
  expect(posts).toHaveLength(1);
  expect((screen.getByLabelText("Отгрузить КБ1") as HTMLInputElement).value).toBe("999");
});

it("«Самовывоз» hides the carrier and the address, and neither is sent", async () => {
  await open();
  await waitFor(() => expect((screen.getByLabelText("Перевозчик") as HTMLSelectElement).value).toBe("СДЭК"));
  fill("Способ доставки", "САМОВЫВОЗ");
  expect(screen.queryByLabelText("Перевозчик")).toBeNull();
  expect(screen.queryByLabelText("Адрес доставки")).toBeNull();
  fill("Отгрузить КБ1", "10");
  fireEvent.click(create());
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ terms: "САМОВЫВОЗ", carrier: "", shipping_point: "", contact: "Орлова М." });
});

it("INT-07: a request far above the stock says how much is on stock, how much will be taken and what is missing; «В отправках» is a column", async () => {
  await open();
  expect(screen.getByRole("columnheader", { name: "В отправках" })).toBeTruthy();
  fill("Отгрузить КБ1", "999");
  expect(screen.getByText("на складе 60 — наберём 60, не хватает 939")).toBeTruthy();
  expect(screen.queryByText("нет нигде")).toBeNull();
});

it("INT-07: «В отправках» shows the server value, and «0» (not empty / NaN) when an old server omits in_shipments", async () => {
  render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} />);
  await pick("500К.1");
  const cells = (name: string) => [...screen.getByText(name).closest("tr")!.querySelectorAll("td")].map((cell) => cell.textContent);
  expect(cells("Сборка КБ1")[4]).toBe("15");
  cleanup();
  await open();
  expect(cells("Сборка КБ1")[4]).toBe("0");
  expect(document.body.textContent).not.toMatch(/NaN|undefined/);
});

it("INT-07: with stock «без заказа» below the shortage the pill says how many will be picked and how many are missing", async () => {
  await open();
  fill("Отгрузить КБ2", "999");
  await screen.findByText("FRX.26.000032");
  expect(screen.getByText("на складе нет — ниже есть 70 без заказа, наберём 70, не хватает 929")).toBeTruthy();
});

it("INT-14: letter case does not matter; an unknown, a fully shipped and an unfinished project number get different words", async () => {
  goods.push({ ...good("g8", "КБ1", "5", "5", "0", "S"), project: "900К.1" });
  try {
    render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} />);
    await pick("999Z");
    expect(screen.getByText("Проекта «999Z» нет среди неотгруженных.")).toBeTruthy();
    const project = screen.getByLabelText(/Проект \/ заказчик/);
    fireEvent.change(project, { target: { value: "900К.1" } });
    expect(screen.getByText("Проект 900К.1 отгружен полностью — заявка не нужна.")).toBeTruthy();
    for (const value of ["", "394"]) {
      fireEvent.change(project, { target: { value } });
      expect(screen.getByText("Выберите проект — покажем его КБ.")).toBeTruthy();
    }
    fireEvent.change(project, { target: { value: " 394к.10 " } });
    expect(await screen.findByText("Сборка КБ2")).toBeTruthy();
  } finally { goods.pop(); }
});

it("INT-14: a list that did not load is not «проекта нет»", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "сбой" }), { status: 500 })));
  render(<ShipmentRequestWindow close={vi.fn()} reload={vi.fn()} initialProject="394К.10" />);
  expect(await screen.findByText(/Список проектов не загружен/)).toBeTruthy();
});

it("INT-14: when the stock without an order covers the whole shortage nothing is «не хватает 0»; the ГРН is a print link of the app", async () => {
  await open(vi.fn());
  fill("Отгрузить КБ2", "50");
  await screen.findByText("FRX.26.000032");
  expect(screen.getByText("на складе нет — ниже есть 70 без заказа, наберём 50")).toBeTruthy();
  expect(document.body.textContent).not.toContain("не хватает 0");
  expect(screen.getByRole("button", { name: "FRX.26.000032" }).className).toBe("grn-link");
});

const QUESTION = "«терминал ТК, самовывоз с терминала» — это адрес доставки? Если груз забирает сам заказчик, выберите условие «Самовывоз»";
const madeShipment = { id: "s9", status: "Упакована", ready_to_ship: false, pl_number: "PL394К.10-3", created_at: "2026-12-27T09:00:00", lines: [{ id: "l1", project: "394К.10", item_index: "КБ1", picked: "10" }] };

it("INT-07: the created request goes to the page with its number, stage and the server's words", async () => {
  created = { shipment: madeShipment, warnings: [QUESTION] };
  const close = vi.fn(), done = vi.fn();
  render(<ShipmentRequestWindow close={close} reload={vi.fn()} onDone={done} />);
  await pick("394К.10");
  await screen.findByText("Сборка КБ1");
  fill("Отгрузить КБ1", "10");
  fireEvent.click(create());
  await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
  expect(done).toHaveBeenCalledWith({ done: "Заявка создана: 394К.10 · КБ1 · PL394К.10-3, этап «Упаковано»", said: [QUESTION] }, madeShipment, expect.any(Number));
  expect(close).toHaveBeenCalledTimes(1);
});

it("INT-07: opened where nobody shows the result (a project card), the window itself says it and offers the shipment", async () => {
  created = { shipment: madeShipment, warnings: [QUESTION] };
  const close = vi.fn();
  render(<ShipmentRequestWindow close={close} reload={vi.fn()} initialProject="394К.10" />);
  await screen.findByText("Сборка КБ1");
  fill("Отгрузить КБ1", "10");
  fireEvent.click(create());
  const dialog = within(await screen.findByRole("dialog", { name: "Заявка на отгрузку" }));
  expect(await dialog.findByText(/^Заявка создана: 394К\.10/)).toHaveClass("success-banner");
  expect(dialog.getByText(QUESTION).closest(".warning-inline")).toBeInTheDocument();
  expect(dialog.queryByRole("button", { name: /^Создать заявку/ })).toBeNull();
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "Открыть отправку" }));
  expect(window.location.search).toBe("?section=intake&shipment=s9");
  fireEvent.click(dialog.getByRole("button", { name: "Закрыть окно" }));
  expect(close).toHaveBeenCalledTimes(1);
  window.history.replaceState({}, "", "/");
});

it("INT-22: «Организация» is the first delivery field, «Получатель» next to it", async () => {
  await open();
  const order = [...document.querySelectorAll(".delivery-fields .delivery-label")].map((label) => label.textContent);
  expect(order.slice(0, 4)).toEqual(["Организация", "Получатель", "Телефон", "Адрес доставки"]);
});
