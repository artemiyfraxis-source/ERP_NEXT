import { render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000009", version: 1, project: "P-1", item_index: "КБ9", product_name: "Жгут",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-10-05T10:00:00+02:00", updated_at: "2026-10-05T10:00:00+02:00", issued_at: null,
};
const kit: KitsetBom = { project: "P-1", index: "КБ9", name: "Жгут", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: [] };

afterEach(() => vi.restoreAllMocks());

/* Справочники генератора одни на все сборки: второе открытие (другая КБ, вкладка туда-обратно) их не перечитывает. */
it("reads each generator reference once per session, however many times the generator is opened", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    const body = path.split("?")[0] === "/api/techcards/templates" ? { metadata: null, items: [] }
      : path.includes("/assembly/drafts") ? { items: [] } : { metadata: null, columns: [], records: [] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  const refPaths = () => spy.mock.calls.map(([input]) => String(input))
    .filter((path) => path.startsWith("/api/references/") || path.startsWith("/api/techcards/templates"));
  const first = render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  await waitFor(() => expect(first.container.querySelector("[role=tab]")).not.toBeNull());
  const afterFirst = refPaths();
  expect(afterFirst.length).toBeGreaterThanOrEqual(9);
  expect(new Set(afterFirst).size).toBe(afterFirst.length);
  first.unmount();
  const second = render(<TcGenerator card={{ ...card, item_index: "КБ10" }} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} />);
  await waitFor(() => expect(second.container.querySelector("[role=tab]")).not.toBeNull());
  expect(refPaths()).toEqual(afterFirst);
});
