import { afterEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { InstrumentConcession } from "./InstrumentConcession";
import type { InstrumentConcessionState } from "./api";

const base: InstrumentConcessionState = {
  can_grant: true, margin: 0.1, orientation: "Сторона 1 (отмечена точкой) → к порту 1 ВАЦ, сторона 2 → к порту 2",
  orientation_mark: true, ports: "Сторона 1 → порт 1 ВАЦ, сторона 2 → порт 2",
  measured: { file_id: "f1", measured_on: "2026-12-01", connections: 1, range_line: "Применять до 6 ГГц", applicable_ghz: 6,
    top_ghz: 18, norm: "ESCC 3402/003 — КСВН ≤ 1,1 + 0,008·F до 18 ГГц" },
  active: null, preview: null, unrecorded: null,
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => vi.restoreAllMocks());

it("previews the worst point inside fmax and grants only an allowed concession", async () => {
  const preview = { fmax_ghz: 12, allowed: true, refusal: "", worst_vswr: 1.25, worst_vswr_ghz: 12, norm_at_worst: 1.196,
    excess: 0.054, excess_ghz: 12, excess_value: 1.25, excess_norm: 1.196, max_loss_db: 0.087, max_loss_ghz: 12 };
  const granted = { ...base, active: { id: "c1", fmax_ghz: 12, line: "Допущен к применению до 12 ГГц · КСВН ≤ 1,25 (на 12 ГГц)",
    label_line: "", granted_at: "2026-12-01T12:00:00", granted_by: "Васильев А.", current: true } };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (init?.method === "POST") return json(granted);
    return json(url.includes("fmax_ghz=12") ? { ...base, preview } : base);
  });
  render(<InstrumentConcession instrumentId="si034" refreshKey={0} />);
  expect(await screen.findByText("Применять до 6 ГГц")).toBeInTheDocument();
  expect(screen.getByText("Сторона 1 → порт 1 ВАЦ, сторона 2 → порт 2")).toBeInTheDocument();
  expect(screen.getByText(/отметьте сторону 1 точкой маркера/)).toHaveClass("tone-warn");
  fireEvent.click(screen.getByRole("button", { name: "Допустить с отклонением…" }));
  fireEvent.change(screen.getByLabelText("Допустить до, ГГц"), { target: { value: "12" } });
  expect(await screen.findByText(/Худшая точка: КСВН 1,25 на 12 ГГц/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Допустить до 12 ГГц" }));
  expect(await screen.findByText(/Допущен к применению до 12 ГГц/)).toHaveClass("tone-ok");
  const post = fetch.mock.calls.find(([, init]) => init?.method === "POST");
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({ fmax_ghz: 12 });
});

it("shows the refusal and keeps the button off; no grant button without the right", async () => {
  const refused = { fmax_ghz: 18, allowed: false, refusal: "На 18 ГГц КСВН 1,4 при норме ≤ 1,244 — превышение 0,156, допускается не больше +0,1" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    json(String(input).includes("fmax_ghz=18") ? { ...base, preview: refused } : base));
  const { unmount } = render(<InstrumentConcession instrumentId="si034" refreshKey={0} />);
  fireEvent.click(await screen.findByRole("button", { name: "Допустить с отклонением…" }));
  fireEvent.change(screen.getByLabelText("Допустить до, ГГц"), { target: { value: "18" } });
  expect(await screen.findByRole("alert")).toHaveTextContent("На 18 ГГц КСВН 1,4");
  expect(screen.getByRole("button", { name: "Допустить до 18 ГГц" })).toBeDisabled();
  unmount();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...base, can_grant: false }));
  render(<InstrumentConcession instrumentId="si034" refreshKey={0} />);
  expect(await screen.findByText("Применять до 6 ГГц")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Допустить с отклонением…" })).toBeNull();
});

it("tells that the owner's decision belongs to the earlier measurement once a newer one is in the card", async () => {
  const stale = { ...base, active: { id: "c1", fmax_ghz: 12, line: "Допущен к применению до 12 ГГц", label_line: "",
    granted_at: "2026-12-01T12:00:00", granted_by: "Васильев А.", current: false } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(stale));
  render(<InstrumentConcession instrumentId="si034" refreshKey={0} />);
  expect(await screen.findByText(/Решение владельца относится к прежнему замеру — отзовите или выдайте заново/)).toBeInTheDocument();
});
