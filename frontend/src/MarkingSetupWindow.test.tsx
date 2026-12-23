import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { calibratedLabel, MarkingSetupWindow } from "./MarkingSetupWindow";
import { markingApi, type MarkingCatalog, type MarkingGeometry, type MarkingProfile } from "./markingApi";
import { axisCorrection, correctionWords, printableProblem, withMovedZone, withResizedZone } from "./markingLabelCanvas";
import { setRightsPrincipal } from "./rights";

vi.mock("./MachineSetup", () => ({ MachineSetupPart: ({ inventory }: { inventory: string }) => <div data-testid="machine-setup">наладка {inventory}</div> }));

const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABAQAAAAA3bvkkAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==";
// The prod label of 08.12: zone 2 reaches 98,7 mm, the driver prints to 95,7 mm.
const wide: MarkingGeometry = { width_mm: 100, height_mm: 20, rotation: 0, feed_direction: "height", zones: [
  { x: 12.7, y: 1, width: 34, height: 18 }, { x: 64.7, y: 1, width: 34, height: 18 },
], blank_zones: [{ x: 47.7, y: 0, width: 16, height: 20 }], offset_x_mm: 0, offset_y_mm: 0, min_font_mm: 1.6, max_font_mm: 5, max_lines: 3, alignment: "center", peel: true };
const fitting: MarkingGeometry = { ...wide, zones: [{ x: 12.7, y: 1, width: 30, height: 18 }, { x: 60.7, y: 1, width: 30, height: 18 }], blank_zones: [{ x: 43.7, y: 0, width: 16, height: 20 }] };
const profile: MarkingProfile = { id: "p1", equipment_id: "unit", name: "100×20", version: 4, calibrated: true, geometry: fitting };
const second: MarkingProfile = { id: "p2", equipment_id: "unit", name: "60×15", version: 1, calibrated: false, geometry: { ...fitting, width_mm: 60, height_mm: 15, zones: [{ x: 2, y: 1, width: 20, height: 12 }], blank_zones: [] } };
const catalog: MarkingCatalog = {
  machines: [{ equipment_id: "unit", inventory_number: "ОБ.101", name: "ZCUT-RT430", profiles: [profile, second], binding: { version: 2, machine_id: "pc-id", printer: "Godex EZ2350i" } }],
  printers: [{ machine_id: "pc-id", pc: "SK-PC", ip: "192.168.1.70", name: "Godex EZ2350i", driver: "Godex", port: "USB001", kind: "gdi_png", present: true, online: true }],
};

beforeEach(() => {
  vi.spyOn(markingApi, "machines").mockImplementation(async () => structuredClone(catalog));
  vi.spyOn(markingApi, "profile").mockImplementation(async (current, geometry, calibrated, name) => ({ ...current, name: name ?? current.name, geometry, calibrated, version: current.version + 1 }));
  vi.spyOn(markingApi, "calibration").mockResolvedValue({ png_b64: png, sha256: "x", width_mm: 100, height_mm: 20, orientation: "landscape", dpi: 300, batch_id: "trial" });
});
afterEach(() => { vi.restoreAllMocks(); setRightsPrincipal(null); });

function open(overrides: Partial<Parameters<typeof MarkingSetupWindow>[0]> = {}) {
  return render(<MarkingSetupWindow equipmentId="unit" inventory="ОБ.101" title="Наладка" canEdit canWrite pendingSetup={false} close={vi.fn()} {...overrides} />);
}
const zones = () => screen.getAllByTestId("text-zone");

it("lists only this machine's labels and draws the zones to scale from the geometry", async () => {
  open();
  await screen.findByRole("heading", { name: /Наладка · ОБ\.101/ });
  expect(screen.queryByLabelText("Станок")).toBeNull();
  expect(screen.getByRole("button", { name: /100 × 20 мм/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText(/нужна калибровка/, { selector: ".ms-prof-sub" })).toBeInTheDocument();
  expect(zones()).toHaveLength(2);
  expect(zones()[0].style.left).toBe("12.7%");
  expect(zones()[0].style.width).toBe("30%");
  expect(zones()[1].style.left).toBe("60.7%");
  expect(screen.getByTestId("blank-zone")).toHaveTextContent("сгиб вокруг провода · 16 мм");
  expect(screen.getByText("Текст · левая половина")).toBeInTheDocument();
  expect(screen.getByText("Текст · правая половина")).toBeInTheDocument();
});

it("hatches the strip the printer cannot reach at the right edge", async () => {
  open();
  await screen.findAllByTestId("text-zone");
  const strip = screen.getByTestId("unprintable");
  expect(strip).toHaveTextContent("не печатается");
  expect(parseFloat(strip.style.left)).toBeCloseTo(95.68, 2);
  expect(parseFloat(strip.style.width)).toBeCloseTo(4.32, 2);
});

it("warns about a zone beyond the printable width but still lets the layout be saved to fix it", async () => {
  vi.mocked(markingApi.machines).mockResolvedValue({ ...catalog, machines: [{ ...catalog.machines[0], profiles: [{ ...profile, geometry: wide }] }] });
  open();
  await screen.findAllByTestId("text-zone");
  expect(screen.getByRole("alert")).toHaveTextContent("Текстовая зона «Текст 2» выходит за правый край печати: до 98,7 мм, принтер печатает до 95,7 мм");
  expect(zones()[1].className).toContain("bad");
  fireEvent.change(screen.getByLabelText("Строк не более"), { target: { value: "2" } });
  expect(screen.getByRole("button", { name: "Сохранить" })).toBeEnabled();
});

it("moves a zone with the arrow keys by 0,1 mm and keeps it inside the printable area", async () => {
  open();
  await screen.findAllByTestId("text-zone");
  fireEvent.keyDown(zones()[1], { key: "ArrowRight" });
  expect(zones()[1].style.left).toBe("60.8%");
  for (let step = 0; step < 6; step += 1) fireEvent.keyDown(zones()[1], { key: "ArrowRight", shiftKey: true });
  // 95,6 − 30 = 65,6: not one step further.
  expect(zones()[1].style.left).toBe("65.6%");
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(markingApi.profile).toHaveBeenCalledTimes(1));
  const saved = vi.mocked(markingApi.profile).mock.calls[0];
  expect(saved[1].zones[1].x).toBe(65.6);
  expect(saved[2]).toBe(false);
});

it("clamps moves and resizes: printable edge, label edge, blank zones and the other text zone", () => {
  const moved = withMovedZone(fitting, 1, { x: 80, y: 30 });
  expect(moved.zones[1]).toMatchObject({ x: 65.6, y: 2 });
  // Into the blank zone: the zone stops in front of it and the y slide still works.
  expect(withMovedZone(fitting, 0, { x: 40, y: 1 }).zones[0].x).toBe(12.7);
  expect(withMovedZone(fitting, 0, { x: 40, y: 1 }).zones[0].y).toBe(1);
  expect(withMovedZone(fitting, 0, { x: -5, y: -5 }).zones[0]).toMatchObject({ x: 0, y: 0 });
  // Both text zones of a flag keep one size and stay clear of the blank zone and of the printable edge.
  const grown = withResizedZone(fitting, 1, { width: 50, height: 30 });
  expect(grown.zones[1].x + grown.zones[1].width).toBeLessThanOrEqual(95.6);
  expect(grown.zones[0].width).toBe(grown.zones[1].width);
  expect(grown.zones[0].height).toBe(grown.zones[1].height);
  expect(printableProblem(grown)).toBeNull();
  expect(printableProblem(wide)).toContain("«Текст 2»");
  expect(printableProblem({ ...wide, rotation: 90 })).toBeNull();
});

it("computes the ruler correction per axis in words", () => {
  const x = axisCorrection(0, 12.7, 15.7);
  expect(x).toMatchObject({ delta: -3, next: -3, limited: false });
  expect(correctionWords("ширине", x)).toBe("Сейчас смещение по ширине 0,0 мм. Получилось 15,7 вместо 12,7 → сдвинуть на −3,0 мм. Новое смещение −3,0 мм.");
  expect(axisCorrection(-1.5, 1, 0.5).next).toBe(-1);
  expect(axisCorrection(4, 2, 0).limited).toBe(true);
  expect(correctionWords("подаче", axisCorrection(0, 1, 1))).toBe("Смещение по подаче без изменений: 0,0 мм.");
});

it("calibrates by ruler: trial, measurement, words, save offsets with the calibrated flag, then a check print", async () => {
  vi.mocked(markingApi.machines).mockResolvedValue({ ...catalog, machines: [{ ...catalog.machines[0], profiles: [{ ...profile, calibrated: false }] }] });
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Калибровать по линейке…" }));
  fireEvent.click(screen.getByRole("button", { name: "Напечатать пробную" }));
  await screen.findByText(/Пробная напечатана/);
  expect(markingApi.calibration).toHaveBeenCalledWith(expect.objectContaining({ id: "p1" }), "АБВ 123", true, expect.any(String));
  expect(document.querySelector(".ms-meas")).toHaveTextContent("нужно 12,7");
  fireEvent.change(screen.getByLabelText("Слева до текста, мм"), { target: { value: "15,7" } });
  fireEvent.change(screen.getByLabelText("Сверху до текста, мм"), { target: { value: "1,0" } });
  const calc = document.querySelector(".ms-calc") as HTMLElement;
  expect(calc).toHaveTextContent("Сейчас смещение по ширине 0,0 мм. Получилось 15,7 вместо 12,7 → сдвинуть на −3,0 мм. Новое смещение −3,0 мм.");
  expect(calc).toHaveTextContent("Смещение по подаче без изменений");
  fireEvent.click(screen.getByRole("button", { name: "Сохранить и напечатать проверочную" }));
  await waitFor(() => expect(markingApi.calibration).toHaveBeenCalledTimes(2));
  const calls = vi.mocked(markingApi.profile).mock.calls;
  expect(calls).toHaveLength(2);
  expect(calls[0][1]).toEqual({ ...fitting, offset_x_mm: -3, offset_y_mm: 0 });
  expect(calls[0][2]).toBe(false);
  // The raster changed, so the server dropped the flag: the second save confirms it on the new version.
  expect(calls[1][0]).toMatchObject({ version: 5 });
  expect(calls[1][2]).toBe(true);
  expect(vi.mocked(markingApi.calibration).mock.calls[1][0]).toMatchObject({ version: 6 });
  expect(markingApi.machines).toHaveBeenCalledTimes(2);
  await screen.findByText(/Смещение записано: по ширине −3,0 мм/);
  expect((screen.getByLabelText("Слева до текста, мм") as HTMLInputElement).value).toBe("");
});

it("shows the generic setup request only for a pending ETK setup", async () => {
  const { unmount } = open();
  await screen.findAllByTestId("text-zone");
  expect(screen.queryByTestId("machine-setup")).toBeNull();
  expect(screen.queryByText(/Без задания/)).toBeNull();
  unmount();
  open({ pendingSetup: true });
  const section = await screen.findByRole("region", { name: "Запрос на наладку из ЭТК" });
  expect(within(section).getByTestId("machine-setup")).toHaveTextContent("ОБ.101");
});

it("switches to another label of the machine and keeps the numeric form folded", async () => {
  open();
  await screen.findAllByTestId("text-zone");
  expect(screen.getByText("Точно в миллиметрах").closest("details")).not.toHaveAttribute("open");
  fireEvent.click(screen.getByRole("button", { name: /60 × 15 мм/ }));
  expect(await screen.findByRole("heading", { name: /60 × 15 мм · этикетка/ })).toBeInTheDocument();
  expect(zones()).toHaveLength(1);
});

it("shows the calibration day: DD.MM this year, with the year otherwise, bare without a journal entry", () => {
  const today = new Date("2026-12-08T00:00:00+01:00");
  expect(calibratedLabel("2026-12-08T10:15:00+01:00", today)).toBe("откалибрована 08.12");
  expect(calibratedLabel("2025-03-02T10:15:00+01:00", today)).toBe("откалибрована 02.03.2025");
  expect(calibratedLabel(null, today)).toBe("откалибрована");
});
