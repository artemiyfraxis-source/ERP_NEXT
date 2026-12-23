import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { VnaBench } from "./VnaBench";
import { VnaBench as OldBench } from "./vnaClassic/VnaBench";

/* Окно закрыли или сменили, пока ждали ответ: что бы ни продолжилось после ожидания, в прибор оно ничего не шлёт. Две двери к прибору —
   `act` (все действия) и `showScreen` («Показать на ВАЦ»); их держат в руках части окна, здесь они подменены. Данные выдуманные. */
const { held, failure, editor } = vi.hoisted(() => {
  type Mod = Record<string, unknown>;
  const held: { retry?: (said: object) => void; show?: (id: string) => Promise<string> } = {};
  return { held,
    failure: async (original: () => Promise<Mod>) => ({ ...await original(), BenchFailure: ({ onRetry }: { onRetry: (said: object) => void }) => { held.retry = onRetry; return null; } }),
    editor: async (original: () => Promise<Mod>) => ({ ...await original(), VnaScreensEditor: ({ show }: { show: (id: string) => Promise<string> }) => { held.show = show; return "экраны"; } }) };
});
vi.mock("./VnaBenchFailure", (original) => failure(original as never));
vi.mock("./vnaClassic/VnaBenchFailure", (original) => failure(original as never));
vi.mock("./VnaScreensEditor", (original) => editor(original as never));
vi.mock("./vnaClassic/VnaScreensEditor", (original) => editor(original as never));
afterEach(() => { vi.restoreAllMocks(); });

const STATE = { device: { pc_name: "ОТК-ВАЦ", agent_online: true, vna_online: true, agent_version: "2.14.0", instrument_number: "ВО.902", instrument_id: "vna", model: "Planar S50180", serial: "1", s2vna_ready: true, warmup_min: 60, temperatures: null,
  acm: null, refusal: null, read_at: null }, calibration: { valid: true, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2099-12-22T19:00:00+01:00", reason: null, temperatures: null }, due: [], restore_fence: null,
session: { id: "s1", version: 5, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }],
  command: null, items: [], checks: [], cables: [] } };

it.each([["the new", VnaBench], ["the old", OldBench]] as const)("%s window is gone: neither `act` nor «Показать на ВАЦ» reaches the instrument; while it is open both do", async (_name, Bench) => {
  delete held.show; delete held.retry;
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    calls.push(`${init?.method ?? "GET"} ${String(input)}`);
    return new Response(JSON.stringify(String(input).includes("/vna-bench/s") && !String(input).includes("/screens") || String(input).includes("/show") ? STATE : { rows: [], screens: [], targets: [], tasks: [], instruments: [], truncated: false, waiting_total: 0 }), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  const posts = () => calls.filter((call) => call.startsWith("POST "));
  const view = render(<Bench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Настроить экраны ВАЦ", hidden: true }));
  await waitFor(() => expect(held.show).toBeTruthy());
  const show = () => held.show!("e1");
  held.retry!({});
  await waitFor(() => expect(posts()).toHaveLength(1));
  await waitFor(async () => expect(await show()).toBe(""));
  expect(posts()).toHaveLength(2);
  view.unmount();
  calls.length = 0;
  held.retry!({});
  expect(await show()).toBe("Окно закрыто — экран на ВАЦ не отправлен");
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(calls).toEqual([]);
});
