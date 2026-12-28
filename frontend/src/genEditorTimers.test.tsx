import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { KitsetBom, ProjectTechcard } from "./api";
import { HarnessEditorWorkspace } from "./harness/editor/HarnessEditorWorkspace";
import { TcGenerator } from "./TcGenerator";
import { backToInput, checkList, toCheck } from "./test/pressBuild";

/* Кадр, отложенный генератором или редактором жгута, отменяется вместе с экраном: сработав позже, он искал бы поле в чужом. */

let frames: Map<number, () => void>;
beforeEach(() => {
  frames = new Map(); let last = 0;
  vi.stubGlobal("requestAnimationFrame", (run: () => void) => { frames.set(++last, run); return last; });
  vi.stubGlobal("ResizeObserver", class { observe() { /* размеров в тесте нет */ } unobserve() { /* — */ } disconnect() { /* — */ } });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => { frames.delete(id); });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const play = () => { for (const [id, run] of [...frames]) { frames.delete(id); run(); } };

const card = { id: "40000000-0000-0000-0000-000000000001", version: 1, project: "P-100", item_index: "КБ1", product_name: "Жгут XHP 150мм", source_calculation: "", deadline: null, status: "Черновик", revision: 0,
  document: null, manual_operation_keys: [], created_at: "2026-09-23T10:00:00+02:00", updated_at: "2026-09-23T10:00:00+02:00", issued_at: null } as ProjectTechcard;
const kit = { project: "P-100", index: "КБ1", name: "Жгут XHP 150мм", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: [
  { id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 }, { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
  { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 }] } as unknown as KitsetBom;
const openGenerator = async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input).split("?")[0];
    const body = path === "/api/techcards/templates" ? { metadata: null, items: [] } : path === "/api/references/tech-operations" ? { metadata: null, columns: [], records: [] } : null;
    if (!body) throw new Error(`Unexpected request: ${path}`);
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  const view = render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  await screen.findByRole("button", { name: "Проверить ЭТК" });
  frames.clear();
  return view;
};

it("генератор: «Проверить ЭТК» прокручивает к шагам; закрыли сразу — документ никто не читает", async () => {
  const view = await openGenerator();
  toCheck();
  expect(frames.size).toBeGreaterThan(0);
  const steps = document.querySelector<HTMLElement>(".tcgen .gen-steps")!;
  steps.scrollIntoView = vi.fn();
  play();
  expect(steps.scrollIntoView).toHaveBeenCalledTimes(1);
  backToInput(); toCheck();
  view.unmount();
  expect(frames.size).toBe(0);
  const find = vi.spyOn(document, "querySelector");
  play();
  expect(find).not.toHaveBeenCalled();
});

it("генератор: «Исправить…» ставит фокус в поле; закрыли сразу — ничего не ищет", async () => {
  const view = await openGenerator();
  const fix = () => { toCheck(); frames.clear(); fireEvent.click(within(checkList()).getAllByRole("button", { name: /^(Исправить|Указать|Выбрать|Открыть|К )/ })[0]); };
  fix();
  expect(frames.size).toBe(1);  // эффект сам себя перезапускает: свой кадр он при этом не отменяет
  view.unmount();
  expect(frames.size).toBe(0);
});

it("редактор жгута: поле под фокусом выделяется; закрыли сразу — нет", () => {
  const open = () => render(<HarnessEditorWorkspace harnessId="h1" harnessDesignation="Жгут" />);
  const view = open();
  const field = view.container.querySelector<HTMLInputElement>("input:not([type]), input[type=text], input[type=search], input[type=number]")!;
  const select = vi.spyOn(HTMLInputElement.prototype, "select");
  frames.clear();
  field.focus();
  expect(frames.size).toBe(1);
  play();
  expect(select).toHaveBeenCalledTimes(1);
  field.blur(); field.focus();
  expect(frames.size).toBe(1);
  view.unmount();
  expect(frames.size).toBe(0);
  play();
  expect(select).toHaveBeenCalledTimes(1);
});
