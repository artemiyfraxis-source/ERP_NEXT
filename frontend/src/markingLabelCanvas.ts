import type { MarkingGeometry, MarkingRect } from "./markingApi";

/** The Godex driver's hard margins at 300 dpi (agent `CheckInk`): 36 dots on the left are compensated by the agent,
 *  15 dots on the right are physical. The printable width is the label width less 51 dots (~4,32 mm). */
export const DPI = 300;
export const DRIVER_MARGIN_DOTS = 36 + 15;
export const MIN_ZONE_WIDTH = 5;
export const MIN_ZONE_HEIGHT = 3;
const EPS = 1e-6;

export const dots = (mm: number) => Math.round(mm * DPI / 25.4);
export const snap = (value: number) => Math.round(value * 10 + EPS) / 10;
const floor1 = (value: number) => Math.floor(value * 10 + EPS) / 10;
export const round1 = (value: number) => Math.round(value * 10) / 10;

/** «−3,0» — one decimal, comma, a real minus sign. */
export function mm1(value: number): string {
  const text = Math.abs(round1(value)).toFixed(1).replace(".", ",");
  return round1(value) < 0 ? `−${text}` : text;
}

/** The raster is not turned: label axes are the printer's axes, so the driver margin applies to the label's width.
 *  (The server checks only this case too: marking_labels.printable_area_problem.) */
export const rasterUnturned = (geometry: MarkingGeometry) => (geometry.rotation + (geometry.feed_direction === "width" ? 90 : 0)) % 360 === 0;

/** Width of the printable area along the label, mm (label width − 51 dots at 300 dpi). */
export const printableWidthMm = (geometry: MarkingGeometry) => geometry.width_mm - DRIVER_MARGIN_DOTS * 25.4 / DPI;

/** Right edge of a zone is beyond the printable width: same dot rule as the server. */
export const beyondPrintable = (zone: MarkingRect, geometry: MarkingGeometry) =>
  rasterUnturned(geometry) && dots(zone.x + zone.width) > dots(geometry.width_mm) - DRIVER_MARGIN_DOTS;

/** The server's refusal text for the first text zone beyond the printable width (null when all fit). */
export function printableProblem(geometry: MarkingGeometry): string | null {
  const index = geometry.zones.findIndex((zone) => beyondPrintable(zone, geometry));
  if (index < 0) return null;
  const zone = geometry.zones[index];
  return `Текстовая зона «Текст ${index + 1}» выходит за правый край печати: до ${mm1(zone.x + zone.width)} мм, `
    + `принтер печатает до ${mm1(printableWidthMm(geometry))} мм — уменьшите ширину или сдвиньте`;
}

/** Right-most x a zone may reach, mm, on the 0,1 mm grid. */
export const rightLimit = (geometry: MarkingGeometry) =>
  rasterUnturned(geometry) ? floor1((dots(geometry.width_mm) - DRIVER_MARGIN_DOTS) * 25.4 / DPI) : geometry.width_mm;

export const overlaps = (a: MarkingRect, b: MarkingRect) =>
  a.x < b.x + b.width - EPS && b.x < a.x + a.width - EPS && a.y < b.y + b.height - EPS && b.y < a.y + a.height - EPS;

const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), Math.max(low, high));
const fixed = (zone: MarkingRect): MarkingRect => ({ x: snap(zone.x), y: snap(zone.y), width: snap(zone.width), height: snap(zone.height) });

/** Where a dragged zone ends up: snapped to 0,1 mm, inside the printable area, never over another zone. Each axis is
 *  tried alone, so a zone stops at an obstacle and still slides along it. */
export function moveZone(zone: MarkingRect, to: { x: number; y: number }, obstacles: MarkingRect[], geometry: MarkingGeometry): MarkingRect {
  const x = clamp(snap(to.x), 0, rightLimit(geometry) - zone.width);
  const y = clamp(snap(to.y), 0, geometry.height_mm - zone.height);
  let next = zone;
  if (!obstacles.some((other) => overlaps({ ...next, x }, other))) next = { ...next, x };
  if (!obstacles.some((other) => overlaps({ ...next, y }, other))) next = { ...next, y };
  return fixed(next);
}

/** New size of a zone: inside the printable area and short of the obstacle in its way. */
export function resizeZone(zone: MarkingRect, to: { width: number; height: number }, obstacles: MarkingRect[], geometry: MarkingGeometry): MarkingRect {
  let height = clamp(snap(to.height), MIN_ZONE_HEIGHT, geometry.height_mm - zone.y);
  const hit = (candidate: MarkingRect) => obstacles.filter((other) => overlaps(candidate, other));
  for (const other of hit({ ...zone, height })) if (other.y >= zone.y - EPS) height = Math.min(height, floor1(other.y - zone.y));
  if (height < MIN_ZONE_HEIGHT) height = zone.height;
  let width = clamp(snap(to.width), MIN_ZONE_WIDTH, rightLimit(geometry) - zone.x);
  for (const other of hit({ ...zone, height, width })) if (other.x >= zone.x - EPS) width = Math.min(width, floor1(other.x - zone.x));
  if (width < MIN_ZONE_WIDTH) width = zone.width;
  return fixed({ ...zone, width, height });
}

/** Move one text zone. Returns the geometry unchanged when the move is impossible. */
export function withMovedZone(geometry: MarkingGeometry, index: number, to: { x: number; y: number }): MarkingGeometry {
  const zone = geometry.zones[index];
  if (!zone) return geometry;
  const obstacles = [...geometry.blank_zones, ...geometry.zones.filter((_, at) => at !== index)];
  const next = moveZone(zone, to, obstacles, geometry);
  return { ...geometry, zones: geometry.zones.map((row, at) => at === index ? next : row) };
}

/** Resize a text zone. A flag's two zones keep one size (the server requires it), so the other follows. */
export function withResizedZone(geometry: MarkingGeometry, index: number, to: { width: number; height: number }): MarkingGeometry {
  const zone = geometry.zones[index];
  if (!zone) return geometry;
  const obstacles = (at: number) => [...geometry.blank_zones, ...geometry.zones.filter((_, other) => other !== at)];
  const wanted = resizeZone(zone, to, obstacles(index), geometry);
  let { width, height } = wanted;
  // The smaller of the sizes every zone can take is applied to all of them.
  geometry.zones.forEach((row, at) => {
    if (at === index) return;
    const other = resizeZone(row, wanted, obstacles(at), geometry);
    width = Math.min(width, other.width); height = Math.min(height, other.height);
  });
  return { ...geometry, zones: geometry.zones.map((row) => ({ ...row, width, height })) };
}

/** «Слева до текста» / «Сверху до текста»: where the first text zone starts — the value the operator should measure. */
export function expectedStart(geometry: MarkingGeometry): { x: number; y: number } {
  const first = [...geometry.zones].sort((a, b) => a.x - b.x)[0];
  return { x: first?.x ?? 0, y: first?.y ?? 0 };
}

export const OFFSET_LIMIT = 5;
export interface AxisCorrection { old: number; expected: number; measured: number; delta: number; next: number; limited: boolean }
/** new offset = old offset + (expected − measured); the server accepts ±5 mm. */
export function axisCorrection(old: number, expected: number, measured: number): AxisCorrection {
  const delta = round1(expected - measured);
  const raw = round1(old + delta);
  const next = Math.min(OFFSET_LIMIT, Math.max(-OFFSET_LIMIT, raw));
  return { old, expected, measured, delta, next, limited: next !== raw };
}

/** «Сейчас смещение по ширине 0,0 мм. Получилось 15,7 вместо 12,7 → сдвинуть на −3,0 мм. Новое смещение −3,0 мм». */
export function correctionWords(axis: string, value: AxisCorrection): string {
  if (value.delta === 0) return `Смещение по ${axis} без изменений: ${mm1(value.old)} мм.`;
  const move = value.delta > 0 ? `+${mm1(value.delta)}` : mm1(value.delta);
  return `Сейчас смещение по ${axis} ${mm1(value.old)} мм. Получилось ${mm1(value.measured)} вместо ${mm1(value.expected)} → сдвинуть на ${move} мм. `
    + `Новое смещение ${mm1(value.next)} мм${value.limited ? ` (предел ±${OFFSET_LIMIT} мм — сдвиньте зону на этикетке)` : ""}.`;
}

/** «15,7» / «15.7» → 15.7; empty or not a number → null. */
export function parseMm(text: string): number | null {
  const value = text.trim().replace(",", ".");
  return /^\d+(?:\.\d+)?$/.test(value) ? Number(value) : null;
}
