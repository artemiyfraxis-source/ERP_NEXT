import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { GeneratorPane } from "./ProjectEtk";
import { kitsetsApi, techcardsApi, type KitsetBom, type Principal, type ProjectTechcard } from "./api";
import type { AcceptedEntry } from "./tcGenCheck";

/* «Сохранить черновик ЭТК» генератора (обход 21.12, L07): итог — одной строкой у того, кто его показывает (TC-09), счёт —
   непринятые, как у «Проверки»; проверки экрана уходят в конфиг сборки (`formWarnings`), каждая сборка — с редакцией слов. */

type Build = (config: Record<string, unknown>, draftId?: string, origin?: Record<string, unknown>, mode?: "draft" | "issue", accepted?: AcceptedEntry[]) => Promise<boolean>;
let lastBuild: Build | null = null;

vi.mock("./TcGenerator", () => ({
  TcGenerator: ({ onBuild }: { onBuild: Build }) => {
    lastBuild = onBuild;
    return <button type="button" onClick={() => void onBuild({ ops: [] }, undefined, undefined, "draft", [
      { key: "W", text: "Провод не подходит к контакту. W", reason: "", form: true },
      { key: "N", text: "Норма", reason: "по КД" },
    ])}>Сохранить черновик ЭТК</button>;
  },
}));

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000077", version: 3, project: "999К.1", item_index: "КБ1", product_name: "Жгут",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-12-21T10:00:00+03:00", updated_at: "2026-12-21T10:00:00+03:00", issued_at: null,
};
const saved: ProjectTechcard = { ...card, version: 4, document: {
  operations: [], warnings: ["W", "N"], accepted_warnings: [{ key: "N", text: "Норма", reason: "по КД", by: "Т", at: "" }],
} as ProjectTechcard["document"] };
const principal = { user: { id: "u1", name: "Т" }, roles: [], access_level: "user", permissions: { techcards: "edit", tcgen: "edit" } } as unknown as Principal;

afterEach(() => { vi.restoreAllMocks(); lastBuild = null; });

function mockApi() {
  vi.spyOn(kitsetsApi, "bom").mockResolvedValue({ project: "999К.1", index: "КБ1", name: "Жгут", run: "1", part_qty: "1", calc_source: "", calc_ops: [], components: [] } as KitsetBom);
  return vi.spyOn(techcardsApi, "autoBuild").mockResolvedValue(saved);
}

it("TC-09: a host that shows the summary gets it once; the pane shows none; the count is the open ones", async () => {
  const autoBuild = mockApi();
  const onDone = vi.fn((_card: ProjectTechcard, _message: string) => undefined);
  render(<GeneratorPane card={card} principal={principal} onChange={vi.fn()} onDone={onDone} />);
  fireEvent.click(screen.getByRole("button", { name: "Сохранить черновик ЭТК" }));
  await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
  expect(onDone.mock.calls[0][1]).toMatch(/^Черновик ЭТК сохранён .+, не выпущен · не принято предупреждений: 1$/);
  expect(screen.queryByRole("status")).toBeNull();
  // Проверка экрана — в конфиг сборки, принятое — отдельно; редакция слов листа — у каждой сборки.
  const [, , config, , , accepted] = autoBuild.mock.calls[0];
  expect(config).toEqual({ ops: [], formWarnings: ["W"], etkWording: 1 });
  expect(accepted).toEqual([{ key: "N", text: "Норма", reason: "по КД" }]);
});

it("TC-09: without such a host (the old card link) the pane says it itself, once", async () => {
  mockApi();
  render(<GeneratorPane card={card} principal={principal} onChange={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Сохранить черновик ЭТК" }));
  expect(await screen.findByRole("status")).toHaveTextContent(/не принято предупреждений: 1$/);
  expect(screen.getAllByRole("status")).toHaveLength(1);
  expect(lastBuild).not.toBeNull();
});
