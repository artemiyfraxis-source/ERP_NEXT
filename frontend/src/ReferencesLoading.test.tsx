import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReferencesPage } from "./ReferencesPage";
import { api, type Principal } from "./api";

/* «База данных» on prod, 26.10.2026 («БД как-то глючит»): while the lists were loading «Операции» said «Ничего не
   найдено · Показано 0 из 0» and the maps «0»; every visit downloaded the same lists two or three times. */

const owner: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "owner@example.test", name: "Владелец", department: "ERP" },
  roles: ["admin"],
  access_level: "admin",
  permissions: { erpref: "edit", erptctpl: "edit" },
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

const TEMPLATES = { metadata: null, items: [
  { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
] };

/** Every list of the page; `hold` — paths answered only when `release()` is called. */
function serve(hold: string[] = []) {
  const asked: string[] = [];
  const waiting: Array<() => void> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    asked.push(`${init?.method ?? "GET"} ${path}`);
    const answer = () => {
      if (path === "/api/techcards/templates") return json(TEMPLATES);
      if (path === "/api/techcards/connector-families") return json({ items: [], match: null, series_count: 0 });
      if (path === "/api/references/maps") return json({ suppliers: [{ key: "example.ru", value: "Поставщик" }], countries: [], gost_awg: [] });
      if (path === "/api/references/bases") return json({ bases: [] });
      if (path.startsWith("/api/references/coverings?")) return json({ rows: [], titles: {}, kinds: {} });
      if (path === "/api/references/column-views") return json({ views: {}, can_edit: false });
      if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [] });
      if (path === "/api/references/cables") return json({ columns: [], counts: { coax: 0, wire: 0, multi: 0, lan: 0 }, rows: [], gauges: [] });
      if (path === "/api/references/instruments") return json({ instruments: [], count: 0, quantity: 0, custom_columns: [], can_edit_identity: false, can_edit_custom: false });
      if (path === "/api/techcards/connector-series") return json({ series: [], match: null });
      if (path === "/api/references/tech-operations/crimp-codes") return json({ owners: {} });
      if (path === "/api/references/tech-operations/crimp-targets") return json({ by_code: {} });
      if (path === "/api/references/equipment-models") return json({ models: [], screen_groups: [] });
      if (path === "/api/references/equipment-links/report") return json({});
      if (path === "/api/references/equipment-shown") return json({ ids: [] });
      if (path === "/api/references/equipment-setup-by") return json({ technician_ids: [] });
      if (path === "/api/references/test-write") return json({ ok: true });
      throw new Error(`Unexpected request: ${path}`);
    };
    if (hold.some((item) => path.startsWith(item))) return new Promise<Response>((resolve) => waiting.push(() => resolve(answer())));
    return answer();
  });
  return { asked, release: () => waiting.splice(0).forEach((resolve) => resolve()) };
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("says «Загрузка…» while the operations and the maps are loading, never «Ничего не найдено» or 0", async () => {
  const { release } = serve(["/api/techcards/templates", "/api/references/maps"]);
  render(<ReferencesPage principal={owner} />);
  expect(await screen.findByText("Загрузка…")).toBeInTheDocument();
  expect(screen.queryByText("Ничего не найдено.")).toBeNull();
  expect(screen.queryByText(/^Показано 0 из 0/)).toBeNull();
  // the maps' tabs have no number until the maps came
  expect(screen.getByRole("button", { name: "Домен → поставщик" })).toHaveTextContent(/^Домен → поставщик$/);
  fireEvent.click(screen.getByRole("button", { name: "Домен → поставщик" }));
  expect(screen.getByText("Загрузка…")).toBeInTheDocument();
  expect(screen.queryByText("Нет записей")).toBeNull();
  release();
  expect(await screen.findByText("Поставщик", { selector: "td" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Домен → поставщик/, pressed: true })).toHaveTextContent("1");
  fireEvent.click(screen.getByRole("button", { name: /^Операции/ }));
  expect(await screen.findByText("CUT_WIRE_auto")).toBeInTheDocument();
  expect(screen.queryByText("Загрузка…")).toBeNull();
});

it("keeps the summary's count on the open tab while its rows load, not «0»", async () => {
  const { release } = serve(["/api/references/tech-operations?tab=ter"]);
  const fetchMock = vi.mocked(globalThis.fetch);
  const answer = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => String(input) === "/api/references/bases"
    ? json({ bases: [], tabs: { ter: 554 } }) : String(input) === "/api/techcards/connector-series" ? json({ series: [], match: null })
      : String(input) === "/api/references/tech-operations/crimp-codes" ? json({ owners: {} }) : answer(input, init));
  render(<ReferencesPage principal={owner} initialTab="ter" />);
  const tab = await screen.findByRole("button", { name: /^Терминалы/ });
  await waitFor(() => expect(tab).toHaveTextContent("554"));
  expect(screen.getByText("Загрузка…")).toBeInTheDocument();
  release();
  await waitFor(() => expect(screen.queryByText("Загрузка…")).toBeNull());
});

it("downloads each list once per visit: the tab counts, the tab and a switch back share it", async () => {
  const { asked } = serve();
  render(<ReferencesPage principal={owner} />);
  expect(await screen.findByText("CUT_WIRE_auto")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: /^Операции/ })).toHaveTextContent("1"));
  fireEvent.click(screen.getByRole("button", { name: /^Оболочки/ }));
  await waitFor(() => expect(asked).toContain("GET /api/references/coverings?tab=cov"));
  fireEvent.click(screen.getByRole("button", { name: /^Операции/ }));
  expect(await screen.findByText("CUT_WIRE_auto")).toBeInTheDocument();
  const counts = new Map<string, number>();
  for (const path of asked) counts.set(path, (counts.get(path) ?? 0) + 1);
  expect([...counts].filter(([, count]) => count > 1)).toEqual([]);
  for (const path of ["GET /api/techcards/templates", "GET /api/references/tech-operations?tab=op&limit=5000",
    "GET /api/references/coverings?tab=cov", "GET /api/references/tech-operations?tab=mat&limit=5000"]) {
    expect(counts.get(path)).toBe(1);
  }
});

it("asks for every tab's list when the screen opens and a tab switch asks for nothing more", async () => {
  const { asked } = serve();
  render(<ReferencesPage principal={owner} />);
  await waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
  const opened = [...asked];
  const counts = new Map<string, number>();
  for (const path of opened) counts.set(path, (counts.get(path) ?? 0) + 1);
  expect([...counts].filter(([, count]) => count > 1)).toEqual([]);
  for (const tab of ["ob", "ob_support", "ob_applicators", "ob_dies", "ob_tools", "ter", "lug", "coax", "kab_coax", "mat", "op", "cov", "heat_shrink"]) {
    expect(opened, tab).toContain(`GET /api/references/tech-operations?tab=${tab}&limit=5000`);
  }
  for (const path of ["/api/references/cables", "/api/references/instruments", "/api/references/coverings?tab=cov",
    "/api/references/coverings?tab=heat_shrink", "/api/techcards/connector-series", "/api/techcards/connector-families",
    "/api/references/tech-operations?tab=ob&limit=5000&family=true"]) {
    expect(opened, path).toContain(`GET ${path}`);
  }
  for (const label of [/^Монтажные провода/, /^Терминалы/, /^Оболочки/, /^Коаксиальные разъёмы/, /^Оборудование операционное/, /^Разъёмы/, /^Средства измерений/]) {
    fireEvent.click(screen.getByRole("button", { name: label }));
    await waitFor(() => expect(screen.getByRole("button", { name: label, pressed: true })).toBeInTheDocument());
  }
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(asked.filter((path) => path.startsWith("GET /api/references/tech-operations?") || path.includes("/cables")
    || path.includes("/coverings") || path.includes("/instruments") || path.includes("connector-series"))
    .length).toBe(opened.filter((path) => path.startsWith("GET /api/references/tech-operations?") || path.includes("/cables")
    || path.includes("/coverings") || path.includes("/instruments") || path.includes("connector-series")).length);
});

it("gives every equipment chip its final text after the preload, before any tab is visited", async () => {
  serve();
  render(<ReferencesPage principal={owner} />);
  await waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
  for (const name of ["Оборудование операционное", "Оборудование обеспечивающее", "Аппликаторы", "Матрицы", "Инструмент"].map((label) => new RegExp(`^${label}`))) {
    const chip = screen.getByRole("button", { name });
    expect(chip).toHaveTextContent(/\d+ моделей · \d+ шт\./);
  }
  expect(screen.getByRole("button", { name: /^Средства измерений/ })).toHaveTextContent(/записей · \d+ шт\./);
});

it("switches to a tech tab, a cable tab and «Оболочки» with rows in the same act, no «Загрузка…»", async () => {
  serve();
  render(<ReferencesPage principal={owner} />);
  await waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
  for (const label of [/^Терминалы/, /^Монтажные провода/, /^Оболочки/, /^Оборудование операционное/, /^Средства измерений/, /^Разъёмы/]) {
    fireEvent.click(screen.getByRole("button", { name: label }));
    expect(screen.queryByText("Загрузка…"), String(label)).toBeNull();
    expect(screen.getByRole("button", { name: label, pressed: true })).toBeInTheDocument();
  }
});

it("reads the other tabs' lists again once after a burst of writes, without a tab switch", async () => {
  const { asked } = serve();
  render(<ReferencesPage principal={owner} />);
  await waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
  const times = (path: string) => asked.filter((item) => item === `GET ${path}`).length;
  const lists = ["/api/references/tech-operations?tab=lug&limit=5000", "/api/references/cables", "/api/references/coverings?tab=cov"];
  expect(lists.map(times)).toEqual([1, 1, 1]);
  await act(async () => { await api("/api/references/test-write", { method: "POST", body: "{}" }); await api("/api/references/test-write", { method: "POST", body: "{}" }); });
  await waitFor(() => expect(lists.map(times)).toEqual([2, 2, 2]), { timeout: 3000 });
  await new Promise((resolve) => setTimeout(resolve, 700));
  expect(lists.map(times)).toEqual([2, 2, 2]);
});
