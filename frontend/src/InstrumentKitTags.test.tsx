import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { InstrumentLabelForms, ProductionInstrument } from "./api";
import { InstrumentLabelPrint } from "./InstrumentLabelPrint";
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
  expect(await screen.findByText(/нет откалиброванного профиля 10 × 60 мм с поворотом 90°/)).toBeInTheDocument();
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
