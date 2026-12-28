import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkPrintPages } from "./etkPrint";
import { buildPrintDocumentHtml } from "./print";
import { etkRefCard, etkRefDocs } from "./test/etkMainRenders";

/* Рисунок жгута строится один раз на ЭТК, а не на каждую перерисовку листа и не на каждый шаг колеса над схемой ПФ. */

const built = vi.hoisted(() => ({ harness: 0, sketch: 0 }));
vi.mock("./etkDraw", async (original) => {
  const module = await original<typeof import("./etkDraw")>();
  return { ...module, etkDrawHarness: (...args: Parameters<typeof module.etkDrawHarness>) => { built.harness += 1; return module.etkDrawHarness(...args); } };
});
// Эскиз ПФ изделия — тот же рисунок жгута: лист и схема зовут за ним etkPfArt.
vi.mock("./etkPfArt", async (original) => {
  const module = await original<typeof import("./etkPfArt")>();
  return { ...module, etkPfArt: (...args: Parameters<typeof module.etkPfArt>) => { built.sketch += 1; return module.etkPfArt(...args); } };
});

const viewer = { user: { id: "u", email: "t@example.test", name: "Сотрудник", department: "" }, roles: [], permissions: { techcards: "view" } } as unknown as Principal;
const document_ = () => etkRefDocs()["жгут без распиновки"];
const sheet = (card: ProjectTechcard) => <EtkSheet card={card} principal={viewer} onChange={() => undefined} />;

beforeEach(() => {
  built.harness = 0; built.sketch = 0;
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
});
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("the harness block is drawn once for N repaints of the sheet and again only for another card", async () => {
  const card = etkRefCard(document_());
  const { container, rerender } = render(sheet(card));
  await screen.findByText("Схема жгута");
  expect(container.querySelector(".etk-harness svg")).not.toBeNull();
  const first = built.harness;
  expect(first).toBe(1);
  for (let time = 0; time < 20; time += 1) rerender(sheet(card));
  fireEvent.click(screen.getByRole("tab", { name: /^Журнал/ }));
  fireEvent.click(screen.getByRole("tab", { name: /^Операции/ }));
  expect(built.harness).toBe(first);
  // ЭТК пересобрана: данные новые — рисунок новый.
  rerender(sheet({ ...card, version: 4, document: document_() } as ProjectTechcard));
  expect(built.harness).toBe(first + 1);
});

it("the product's sketch in the block card is drawn once while the ПФ scheme is zoomed and moved", async () => {
  const { container } = render(sheet(etkRefCard(document_())));
  fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ }));
  const before = built.sketch;
  fireEvent.click(screen.getByRole("region", { name: /^ПФ 2 · Жгут без распиновки/ }));
  expect(container.querySelector(".pfs-pop .pfs-art")!.innerHTML).toContain("10 пров.");
  expect(built.sketch).toBe(before + 1);
  const canvas = container.querySelector(".pfs-canvas")!, zoom = () => container.querySelector(".pfs-zoom-now")!.textContent, was = zoom();
  for (let step = 0; step < 15; step += 1) fireEvent.wheel(canvas, { deltaY: step % 2 ? 40 : -60, clientX: 100, clientY: 100 });
  fireEvent.pointerDown(canvas, { button: 0, pointerId: 1, clientX: 100, clientY: 100 });
  for (let step = 1; step < 15; step += 1) fireEvent.pointerMove(canvas, { pointerId: 1, clientX: 100 + step * 5, clientY: 100 });
  expect(zoom()).not.toBe(was);
  expect(built.sketch).toBe(before + 1);
});

it("the sketch of the open operation's ПФ is not drawn again on repaints of the sheet", async () => {
  const card = etkRefCard(document_());
  const { rerender } = render(<EtkSheet card={card} principal={viewer} onChange={() => undefined} focus={{ position: 2 }} />);
  await screen.findByText("Схема жгута");
  const first = built.sketch;
  for (let time = 0; time < 20; time += 1) rerender(<EtkSheet card={card} principal={viewer} onChange={() => undefined} focus={{ position: 2 }} />);
  expect(built.sketch).toBe(first);
});

it("print keeps «Схема жгута» on one sheet with its drawing; other headings and figures stay as they were", () => {
  const html = buildPrintDocumentHtml("ТК", [{ title: "Лист", subtitle: "", sign: "", blocks: [
    { figure: "<svg></svg>", caption: "Схема жгута" }, { heading: "Эскиз" }, { figure: "<svg></svg>" }, { figure: "", caption: "Пусто" },
  ] }]);
  expect(html).toContain('<div style="page-break-inside: avoid; break-inside: avoid"><h2>Схема жгута</h2><div class="fig"><svg></svg></div></div><h2>Эскиз</h2><div class="fig"><svg></svg></div><p class="sign">');
  const kit = buildPrintDocumentHtml("ТК", etkPrintPages(etkRefCard(document_()), []));
  expect(kit).toMatch(/<div style="page-break-inside: avoid; break-inside: avoid"><h2>Схема жгута<\/h2><div class="fig"><svg/);
});
