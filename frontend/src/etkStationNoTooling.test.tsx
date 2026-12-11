import { render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkStationDocumentHtml } from "./etkPrintStation";

const principal: Principal = { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: {} };

function techcard(tooling: unknown[]): ProjectTechcard {
  return { id: "t", project: "P-1", item_index: "КБ1", product_name: "Жгут", revision: 1, document: {
    kit: { part_quantity: "10" },
    operations: [{
      position: 1, code: "INS_manual", type: "manual", title: "Монтаж контактов в разъём", fields: {},
      card: { name: "Монтаж контактов в разъём", steps: [{ number: "1", kind: "Операция", text: "Вставить контакты в колодку." }], tooling },
      components: [], semis: [],
    }],
  } } as unknown as ProjectTechcard;
}

afterEach(() => vi.restoreAllMocks());

it("операция без оснастки и оборудования: в листе «У станка» и в печати листа нет заголовка «Оснастка»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  const card = techcard([]);
  render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
  expect(await screen.findByLabelText(/Операция 1/)).toBeInTheDocument();
  expect(screen.queryByText("Оснастка")).toBeNull();
  expect(screen.queryByText(/на входе нет/)).toBeNull();
  expect(etkStationDocumentHtml("ТК", card)).not.toContain("Оснастка");
});

it("операция с оснасткой в карте сохраняет блок «Оснастка»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<EtkSheet card={techcard([{ section: "Инструмент", number: "1", name: "Пинцет" }])} principal={principal} onChange={() => undefined} />);
  expect(await screen.findByText("Оснастка")).toBeInTheDocument();
});
