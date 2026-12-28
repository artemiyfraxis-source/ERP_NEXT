import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MachinesPage } from "./MachinesPage";
import { TechcardsPage } from "./TechcardsPage";
import type { Principal } from "./api";
import { lazyParts } from "./test/lazyParts";

// Настоящие страницы с частями, которые не скачаны заранее: окно сначала «Загрузка…», потом приезжает его код.
lazyParts.ahead = false;

const gates = vi.hoisted(() => {
  const gate = () => { let open: () => void = () => {}; const wait = new Promise<void>((resolve) => { open = resolve; }); return { wait, open: () => open() }; };
  return { work: gate(), etk: gate(), mounted: 0 };
});
vi.mock("./MachineWorkCard", async (original) => { await gates.work.wait; return original(); });
vi.mock("./TechcardWindow", async (original) => {
  await gates.etk.wait;
  const real = await original<typeof import("./TechcardWindow")>();
  return { TechcardWindow: (props: Parameters<typeof real.TechcardWindow>[0]) => { gates.mounted += 1; return <real.TechcardWindow {...props} />; } };
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); window.localStorage.clear(); });

it("the focus comes into the window when its chunk arrives, and «Закрыть» returns it to the tile that opened it", async () => {
  const machine = { key: "machine:u37", kind: "machine", equipment_id: "u37", inventory: "ОБ.037", name: "Автомат резки", pc: "", ip: "", service: "",
    version: "", link: { code: "not_installed", text: "Агент не установлен", tone: "neutral" }, last_seen: null, device: "", state: { text: "—", tone: "neutral" },
    card: false, others: "", article: "", site: "ЦАР", operations: [], family: "Резка", controlled: false, setup: { code: null, label: "не задано" }, pending_setup: 0 };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => (String(input).startsWith("/api/production/machines")
    ? json({ rows: [machine], families: ["Резка"] }) : json({}, 404)));
  render(<MachinesPage />);
  const tile = await screen.findByRole("button", { name: /ОБ\.037/ });
  tile.focus();
  fireEvent.click(tile);
  const loading = screen.getByRole("dialog", { name: "ОБ.037 · Автомат резки" });
  expect(within(loading).getByText("Загрузка…")).toBeInTheDocument();
  expect(loading).toContainElement(document.activeElement as HTMLElement);

  await act(async () => { gates.work.open(); });
  const close = await screen.findByRole("button", { name: "Закрыть окно" });
  const card = screen.getByRole("dialog", { name: "ОБ.037 · Автомат резки" });
  await waitFor(() => expect(card).toContainElement(document.activeElement as HTMLElement));
  fireEvent.click(close);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(tile);
});

it("the ЭТК window by `?card=`, closed while it is still loading: no error, and it does not appear later", async () => {
  const errors = vi.spyOn(console, "error");
  const row = { id: "c1", version: 1, project: "P-100", item_index: "01", product_name: "Жгут", deadline: null, status: "Черновик", revision: 0,
    has_document: false, operations: 0, pf_pending: false, review_note: null, updated_at: "2026-09-23T10:00:00+02:00", issued_at: null };
  // The card itself is still on its way as well (a 404 would close the window by itself).
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => (String(input) === "/api/techcards/projects"
    ? json({ items: [row] }) : String(input) === "/api/techcards/projects/c1" ? new Promise<Response>(() => {}) : json({}, 404)));
  window.history.replaceState({}, "", "/?section=techcards&card=c1");
  const principal: Principal = { user: { id: "30000000-0000-0000-0000-000000000001", email: "engineer@example.test", name: "Инженер", department: "КБ" },
    roles: ["tech_lead"], access_level: "tech_lead", permissions: { techcards: "edit" } };
  render(<TechcardsPage principal={principal} view="projects" />);
  const loading = await screen.findByRole("dialog", { name: "ЭТК P-100 · 01" });
  expect(within(loading).getByText("Загрузка…")).toBeInTheDocument();
  fireEvent.click(within(loading).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(window.location.search).not.toContain("card=");

  await act(async () => { gates.etk.open(); });
  await new Promise((resolve) => setTimeout(resolve, 100));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(gates.mounted).toBe(0);
  expect(errors).not.toHaveBeenCalled();
});
