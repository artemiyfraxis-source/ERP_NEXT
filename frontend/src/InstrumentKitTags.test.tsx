import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, type InstrumentLabelForms, type InstrumentLabelSizes, type ProductionInstrument } from "./api";
import { InstrumentLabelPrint, listPlan } from "./InstrumentLabelPrint";
import { InstrumentKitTags, tagProfile } from "./InstrumentKitTags";
import { markingApi, type MarkingCatalog, type MarkingGeometry, type MarkingPreview } from "./markingApi";

const base = "/api/production/instruments";
const kit = { id: "kit", inventory_number: "ВО.902", name: "Набор мер 6650F27", version: 1 } as ProductionInstrument;
const forms: InstrumentLabelForms = {
  forms: [{ form: "card", title: "На кейс", width_mm: 58, height_mm: 40 }, { form: "lid", title: "В крышку кейса", width_mm: 100, height_mm: 50 }],
  roll: { width_mm: 58, height_mm: 40 },
  tags: [{ text: "ВО.902\nКЗ розетка", png_b64: "QQ==" }, { text: "ВО.902\nКЗ вилка", png_b64: "Qg==" }],
};
const turned: MarkingGeometry = { width_mm: 60, height_mm: 10, rotation: 90, feed_direction: "height", zones: [{ x: 1, y: 1, width: 13, height: 8 }],
  blank_zones: [], offset_x_mm: 0, offset_y_mm: 0, min_font_mm: 1.6, max_font_mm: 1.6, max_lines: 3, alignment: "center" };
const stock: MarkingGeometry = { ...turned, width_mm: 10, height_mm: 60, rotation: 0, zones: [{ x: 1, y: 1, width: 8, height: 13 }] };
const catalog = (geometry: MarkingGeometry, { calibrated = true, online = true } = {}): MarkingCatalog => ({
  machines: [{ equipment_id: "unit", inventory_number: "ОБ.102", name: "Принтер", binding: { version: 1, machine_id: "pc", printer: "Godex" },
    profiles: [{ id: "p", equipment_id: "unit", name: "Бирка", version: 3, calibrated, geometry }] }],
  printers: [{ machine_id: "pc", pc: "pc", name: "Godex", driver: "", port: "", kind: "gdi_png", present: true, online }],
});
const shown = { manifest_hash: "a".repeat(64), labels: forms.tags.map((tag, index) => ({ key: `${index}`, ...tag })), total: 2 } as unknown as MarkingPreview;

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function stage(answer: unknown, status = 200) {
  const posts: { path: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
    if (path === `${base}/label-agent`) return json({ online: true, qr_link_enabled: false });
    if (path === `${base}/kit/label-forms`) return json(answer, status);
    if (init?.method === "POST") { posts.push({ path, body: JSON.parse(String(init.body)) }); return json({ status: "queued", job_ids: ["job"] }); }
    throw new Error(`Unexpected request ${path}`);
  });
  render(<InstrumentLabelPrint instruments={[kit]} close={vi.fn()} />);
  fireEvent.load(screen.getByRole("img"));
  return posts;
}

it("prints the case label by default and the lid sheet when chosen, naming the roll", async () => {
  const posts = stage(forms);
  expect(await screen.findByText("Рулон 58 × 40 мм")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "В крышку кейса" }));
  expect(screen.getByRole("img")).toHaveAttribute("src", expect.stringContaining("form=lid"));
  expect(screen.queryByText(/QR содержит только/)).not.toBeInTheDocument();   // the sheet has no QR
  expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeDisabled();   // its preview has not loaded
  expect(screen.getByText(/Нужен рулон 100 × 50 мм, а в настройках печати — 58 × 40 мм/)).toBeInTheDocument();
  fireEvent.load(screen.getByRole("img"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Печатать 1 этикетку" }));
  await screen.findByText(/Добавлено в очередь/);
  fireEvent.click(screen.getByRole("button", { name: "На кейс" }));
  expect(screen.queryByText(/Добавлено в очередь/)).not.toBeInTheDocument();
  fireEvent.load(screen.getByRole("img"));
  fireEvent.click(screen.getByRole("button", { name: "Печатать 1 этикетку" }));
  await screen.findByText(/Добавлено в очередь/);
  expect(posts).toEqual([{ path: `${base}/kit/label`, body: { copies: 1, form: "lid" } }, { path: `${base}/kit/label`, body: { copies: 1 } }]);
});

it.each([["an older server", { detail: "Not Found" }, 404], ["an unknown answer", {}, 200], ["a card with the shared label", { forms: [], roll: null, tags: [] }, 200]])(
  "shows no switch with %s", async (_name, answer, status) => {
    stage(answer, status as number);
    await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeEnabled());
    expect(screen.queryByRole("group", { name: "Что печатать" })).not.toBeInTheDocument();
    expect(screen.queryByText(/^Рулон/)).not.toBeInTheDocument();
  });

it("takes only a calibrated, bound 10 × 60 profile with the text along the wrap", () => {
  expect(tagProfile(catalog(turned))?.profile.id).toBe("p");
  expect(tagProfile(catalog(turned, { calibrated: false }))).toBeNull();
  expect(tagProfile(catalog(stock))).toBeNull();
  const unbound = catalog(turned); unbound.machines[0].binding = null;
  expect(tagProfile(unbound)).toBeNull();
  const other = catalog(turned); other.machines[0].inventory_number = "ОБ.101";
  expect(tagProfile(other)).toBeNull();   // the same size on another machine is another material
});

it.each<[string, Partial<MarkingGeometry>]>([
  ["a zone too short for «КЗ розетка»", { zones: [{ x: 1, y: 1, width: 12, height: 8 }] }],
  ["a zone too low for three lines", { zones: [{ x: 1, y: 1, width: 13, height: 6 }] }],
  ["a zone on the transparent tail", { zones: [{ x: 20, y: 1, width: 13, height: 8 }] }],
  ["two zones", { zones: [{ x: 1, y: 1, width: 13, height: 4 }, { x: 1, y: 5, width: 13, height: 4 }] }],
  ["letters of different size", { max_font_mm: 3 }], ["two lines at most", { max_lines: 2 }], ["the other turn", { rotation: 270 }],
])("refuses a profile with %s", (_name, change) => {
  expect(tagProfile(catalog({ ...turned, ...change }))).toBeNull();
});

it("keeps the key of an unanswered request when the tab is reopened, and drops it once answered", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue(catalog(turned));
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue({ ...shown, manifest_hash: "b".repeat(64) });
  const done = { id: "b", status: "pending", status_label: "", total: 2, reprint_of: null, jobs: [] } as const;
  const enqueue = vi.spyOn(markingApi, "manualEnqueue").mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(new ApiError("Шлюз", 502)).mockResolvedValueOnce({ ...done, jobs: [] })
    .mockRejectedValueOnce(new ApiError("Принтер не на связи", 409)).mockResolvedValueOnce({ ...done, jobs: [] });
  const onBusy = vi.fn();
  const press = async () => {   // each time the tab is opened anew
    const { unmount } = render(<InstrumentKitTags tags={forms.tags} onBusy={onBusy} close={vi.fn()} />);
    const print = screen.getByRole("button", { name: "Печатать 2 бирки" });
    await waitFor(() => expect(print).toBeEnabled());
    fireEvent.click(print);
    await waitFor(() => expect(screen.queryByRole("alert") ?? screen.queryByText(/Добавлено в очередь/)).toBeInTheDocument());
    unmount();
  };
  for (let turn = 0; turn < 5; turn += 1) await press();
  const keys = enqueue.mock.calls.map(([body]) => body.idempotency_key);
  expect(keys[1]).toBe(keys[0]); expect(keys[2]).toBe(keys[0]);   // lost, gateway error, then the answer
  expect(keys[3]).not.toBe(keys[0]); expect(keys[4]).not.toBe(keys[3]);   // answered; a refusal made no batch
  expect(onBusy.mock.calls.map(([value]) => value)).toEqual(Array.from({ length: 5 }, () => [true, false]).flat());
});

it("queues one tag per measure on the marking printer and keeps the key after a lost answer", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue(catalog(turned));
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shown);
  const enqueue = vi.spyOn(markingApi, "manualEnqueue").mockRejectedValueOnce(new Error("Нет связи"))
    .mockResolvedValue({ id: "b", status: "pending", status_label: "", total: 2, reprint_of: null, jobs: [] });
  render(<InstrumentKitTags tags={forms.tags} close={vi.fn()} />);
  expect(screen.getByRole("img", { name: "Бирка ВО.902 · КЗ розетка" })).toBeInTheDocument();
  const print = screen.getByRole("button", { name: "Печатать 2 бирки" });
  await waitFor(() => expect(print).toBeEnabled());
  fireEvent.click(print);
  await screen.findByRole("alert");
  fireEvent.click(print);
  await screen.findByText("Добавлено в очередь ОБ.102: 2 шт.");
  expect(print).toBeDisabled();
  const [first, second] = enqueue.mock.calls.map(([body]) => body);
  expect(second).toEqual(first);
  expect(first).toMatchObject({ profile_id: "p", profile_version: 3, manifest_hash: shown.manifest_hash,
    lines: [{ text: "ВО.902\nКЗ розетка", quantity: 1 }, { text: "ВО.902\nКЗ вилка", quantity: 1 }] });
});

it("says why tags cannot print: no profile, printer off line, no tags", async () => {
  const machines = vi.spyOn(markingApi, "machines").mockResolvedValue(catalog(stock));
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shown);
  const { unmount } = render(<InstrumentKitTags tags={forms.tags} close={vi.fn()} />);
  expect(await screen.findByText(/у станка ОБ.102 нет откалиброванного профиля бирки меры/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Печатать 2 бирки" })).toBeDisabled();
  unmount();
  machines.mockResolvedValue(catalog(turned, { online: false }));
  const second = render(<InstrumentKitTags tags={forms.tags} close={vi.fn()} />);
  expect(await screen.findByText("Принтер ОБ.102 не на связи")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Печатать 2 бирки" })).toBeDisabled();
  second.unmount();
  render(<InstrumentKitTags tags={[]} problem="Надпись не помещается" close={vi.fn()} />);
  expect(screen.getByText("Надпись не помещается")).toBeInTheDocument();
});

const sizes: InstrumentLabelSizes = { roll: { width_mm: 58, height_mm: 30 }, shared: { width_mm: 58, height_mm: 30 },
  own: { kit: { width_mm: 58, height_mm: 40 }, kit2: { width_mm: 58, height_mm: 40 }, acm: { width_mm: 58, height_mm: 30 } } };

const row = (id: string, inventory_number: string) => ({ id, inventory_number, name: id, version: 1 } as ProductionInstrument);
const adapter = row("adapter", "СИ.034"), acm = row("acm", "ВО.901"), kit2 = row("kit2", "ВО.903");

it("splits a list by the roll and names what does not fit it", () => {
  expect(listPlan([adapter, acm], sizes)).toEqual({ print: [adapter, acm], size: sizes.roll, others: "", problem: "" });
  expect(listPlan([kit, adapter, kit2, acm], sizes)).toEqual({ print: [adapter, acm], size: sizes.roll, others: "ВО.902, ВО.903 — 58 × 40 мм", problem: "" });
  for (const items of [[kit], [kit, kit2]])
    expect(listPlan(items, sizes)).toMatchObject({ print: [], problem: expect.stringContaining("Этикетки в списке — 58 × 40 мм, а в настройках печати рулон 58 × 30 мм") });
  const wide = { ...sizes, roll: { width_mm: 100, height_mm: 50 } };
  expect(listPlan([kit, acm], wide)).toMatchObject({ print: [], problem: expect.stringContaining("к рулону 100 × 50 мм из настроек печати: ВО.902 — 58 × 40 мм; ВО.901 — 58 × 30 мм") });
  expect(listPlan([kit], { ...sizes, roll: null }).problem).toContain("рулон 58 × 30 мм");   // a server before the effective roll
  const many = Array.from({ length: 23 }, (_, index) => row(`k${index}`, `ВО.${100 + index}`));
  const own = Object.fromEntries(many.map((item) => [item.id, { width_mm: 58, height_mm: 40 }]));
  expect(listPlan([adapter, ...many], { ...sizes, own }).others).toMatch(/ВО\.119 и ещё 3 — 58 × 40 мм$/);
});

function list(items: ProductionInstrument[], { status = 200, answer = sizes as unknown } = {}) {
  const posts: { path: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
    if (init?.method === "POST") { posts.push({ path, body: JSON.parse(String(init.body)) }); return json({ status: "queued", job_ids: [] }); }
    if (path === `${base}/label-sizes`) return json(answer, status);
    return json({ online: true, qr_link_enabled: true });
  });
  render(<InstrumentLabelPrint instruments={items} bulk close={vi.fn()} />);
  return posts;
}

it("offers to print only the labels of the roll and names the rest", async () => {
  const posts = list([kit, adapter, kit2, acm]);
  fireEvent.load(screen.getByRole("img"));   // the first card of the list, before the sizes are known
  expect(await screen.findByText("Не напечатаются — другой размер: ВО.902, ВО.903 — 58 × 40 мм")).toBeInTheDocument();
  expect(screen.getByText("Рулон 58 × 30 мм")).toBeInTheDocument();
  const print = screen.getByRole("button", { name: "Печатать только 58 × 30 (2)" });
  expect(screen.getByRole("img", { name: "Предпросмотр этикетки СИ.034" })).toBeInTheDocument();   // one that prints
  expect(print).toBeDisabled();   // its own preview has not loaded
  fireEvent.load(screen.getByRole("img"));
  await waitFor(() => expect(print).toBeEnabled());
  fireEvent.change(screen.getByLabelText("Копий каждой этикетки"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Печатать только 58 × 30 (4)" }));
  expect(screen.getByRole("img").nextElementSibling).toContainElement(screen.getByLabelText("Копий каждой этикетки"));
  await screen.findByText("Добавлено в очередь: 4 шт.");
  expect(screen.getByRole("img").nextElementSibling).toContainElement(screen.getByLabelText("Копий каждой этикетки"));   // stays put
  expect(screen.getByText("Не напечатаны — другой размер: ВО.902, ВО.903 — 58 × 40 мм")).toBeInTheDocument();
  expect(posts).toEqual([{ path: `${base}/labels`, body: { ids: ["adapter", "acm"], copies: 2 } }]);
});

it.each([["an answer", 200, "Печатать только 58 × 30 (1)"], ["a refusal of an older server", 404, "Печатать 2 этикетки"]])(
  "waits for the sizes of a list before printing is possible: %s", async (_name, status, name) => {
    let answer: (response: Response) => void = () => undefined;
    const posts: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (init?.method === "POST") posts.push(String(input));
      if (String(input) === `${base}/label-sizes`) return new Promise<Response>((resolve) => { answer = resolve; });
      return new Response(JSON.stringify({ online: true, qr_link_enabled: true }), { headers: { "Content-Type": "application/json" } });
    });
    render(<InstrumentLabelPrint instruments={[adapter, kit]} bulk close={vi.fn()} />);
    fireEvent.load(screen.getByRole("img"));
    await waitFor(() => expect(screen.queryByText("Проверка связи с принтером…")).not.toBeInTheDocument());
    const print = screen.getByRole("button", { name: "Печатать 2 этикетки" });
    expect(print).toBeDisabled();
    fireEvent.submit(print.closest("form") as HTMLFormElement);
    answer(new Response(JSON.stringify(status === 200 ? sizes : { detail: "Not Found" }), { status, headers: { "Content-Type": "application/json" } }));
    await waitFor(() => expect(screen.getByRole("button", { name })).toBeEnabled());
    expect(posts).toEqual([]);
  });

it("shows the roll of a list that fits it and refuses one that does not", async () => {
  list([adapter, acm]);
  expect(await screen.findByText("Рулон 58 × 30 мм")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Печатать 2 этикетки" })).toBeInTheDocument();
  cleanup();
  const posts = list([kit]);
  expect(await screen.findByRole("alert")).toHaveTextContent("58 × 40 мм, а в настройках печати рулон 58 × 30 мм");
  fireEvent.load(screen.getByRole("img"));
  const print = screen.getByRole("button", { name: "Печатать 1 этикетку" });
  fireEvent.submit(print.closest("form") as HTMLFormElement);
  expect(print).toBeDisabled();
  expect(posts).toEqual([]);
});

it("prints the whole list with a server that does not know the sizes", async () => {
  const posts = list([kit, adapter], { status: 404, answer: { detail: "Not Found" } });
  fireEvent.load(screen.getByRole("img"));
  const print = screen.getByRole("button", { name: "Печатать 2 этикетки" });
  await waitFor(() => expect(print).toBeEnabled());
  fireEvent.click(print);
  await screen.findByText("Добавлено в очередь: 2 шт.");
  expect(posts[0].body).toEqual({ ids: ["kit", "adapter"], copies: 1 });
});

it("keeps the tags reachable and says why a big kit has no lid sheet", async () => {
  stage({ ...forms, forms: forms.forms.slice(0, 1), lid_problem: "В наборе 10 мер, а на лист 100 × 50 мм помещается 9 — лист не печатается" });
  expect(await screen.findByText(/В наборе 10 мер/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "В крышку кейса" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Бирки мер/ })).toBeInTheDocument();
});
