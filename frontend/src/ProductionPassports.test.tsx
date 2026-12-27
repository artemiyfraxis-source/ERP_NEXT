import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PassportProjectCard } from "./api";
import { ProductionPassports } from "./ProductionPassports";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function serve(answer: (path: string) => Response) {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    calls.push(String(input));
    return answer(String(input));
  });
  return calls;
}

afterEach(() => vi.restoreAllMocks());

const PDF = "/api/production/vswr/tasks/t1/serials/1/passport.pdf";
const CARD: PassportProjectCard = {
  project: "591К.3", customer: "ООО «Ромашка»", items: 4, passports: 2,
  kbs: [{ item: "КБ1", name: "Кабель ВЧ", items: [
    { factory_number: "FRX.591К.3.КБ1.1", status: "issued", reason: "", issued_at: "2026-11-30T23:30:00+01:00", issued_local: "2026-12-01T01:30:00", version: 1,
      measured_on: "2026-12-01", public_url: "https://erp.example/p/FRX.591%D0%9A.3.%D0%9A%D0%911.1?k=abc", pdf_url: PDF },
    { factory_number: "FRX.591К.3.КБ1.2", status: "ready", reason: "", issued_at: null, version: null, measured_on: "2026-12-01",
      public_url: "", pdf_url: "/api/production/vswr/tasks/t1/serials/2/passport.pdf" },
    { factory_number: "FRX.591К.3.КБ1.3", status: "rejected", reason: "не принято ОТК", issued_at: null, version: null,
      measured_on: "2026-12-01", public_url: "", pdf_url: "" },
    { factory_number: "FRX.591К.3.КБ1.9", status: "rework", reason: "после доработки — снова в ОТК", issued_at: null, version: null,
      measured_on: null, public_url: "", pdf_url: "" },
    { factory_number: "FRX.591К.3.КБ1.4", status: "unmeasured", reason: "не измерено", issued_at: null, version: null,
      measured_on: null, public_url: "", pdf_url: "" },
    { factory_number: "FRX.591К.3.КБ1.5", status: "accepted_open_box", reason: "Принято, коробка не закрыта", issued_at: null,
      version: null, measured_on: null, public_url: "", pdf_url: "/api/production/vswr/tasks/t1/serials/5/passport.pdf" },
  ] }],
};

function answer(path: string) {
  if (path.startsWith("/api/production/passports/project")) return json(CARD);
  if (path === "/api/production/passports") {
    return json({ projects: [{ project: "591К.3", customer: "ООО «Ромашка»", items: 4, passports: 2, issued: 1, last_issued: "2026-12-01", numbers: ["FRX.591К.3.КБ1.1", "FRX.591К.3.КБ1.2"] }] });
  }
  return json({ detail: "нет" }, 404);
}

it("lists one row per project with the customer, passports of items and the last issue", async () => {
  serve(answer);
  render(<ProductionPassports />);
  const row = (await screen.findByText("591К.3")).closest("tr")!;
  expect(row).toHaveTextContent("ООО «Ромашка»");
  expect(row).toHaveTextContent("2 из 4");
  expect(row).toHaveTextContent("01.12.2026");
  expect(screen.getByText("Последняя выдача")).toBeTruthy();
});

it("opens the project card: КБ, items by factory number, passport state, open / PDF / print, reasons, no ПЗ numbers", async () => {
  const calls = serve(answer);
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const dialog = await screen.findByRole("dialog", { name: "Паспорта — проект 591К.3" });
  await within(dialog).findByText("FRX.591К.3.КБ1.1");
  expect(calls).toContain(`/api/production/passports/project?project=${encodeURIComponent("591К.3")}`);
  expect(within(dialog).getByRole("region", { name: "КБ1" })).toHaveTextContent("Кабель ВЧ");
  const issued = within(dialog).getByText("FRX.591К.3.КБ1.1").closest("tr")!;
  expect(issued).toHaveTextContent("Выдан");
  expect(within(issued).getByRole("link", { name: "Открыть" })).toHaveAttribute("href", CARD.kbs[0].items[0].public_url);
  expect(within(issued).getByRole("link", { name: "PDF" })).toHaveAttribute("href", PDF);
  expect(within(issued).getByRole("button", { name: "Печать" })).toBeInTheDocument();
  const ready = within(dialog).getByText("FRX.591К.3.КБ1.2").closest("tr")!;
  expect(ready).toHaveTextContent("Готов к выдаче");
  expect(within(ready).queryByRole("link", { name: "Открыть" })).toBeNull();
  expect(within(dialog).getByText("FRX.591К.3.КБ1.3").closest("tr")).toHaveTextContent("Не принято ОТК");
  const unmeasured = within(dialog).getByText("FRX.591К.3.КБ1.4").closest("tr")!;
  expect(unmeasured).toHaveTextContent("Не измерено");
  expect(within(unmeasured).queryByRole("button", { name: "Печать" })).toBeNull();
  expect(within(dialog).getByText("FRX.591К.3.КБ1.5").closest("tr")).toHaveTextContent("Принято, коробка не закрыта");
  const rework = within(dialog).getByText("FRX.591К.3.КБ1.9").closest("tr")!;
  expect(rework).toHaveTextContent("На доработке");
  expect(rework).toHaveTextContent("после доработки — снова в ОТК");
  // Причина, повторяющая подпись статуса, не показывается второй раз.
  expect(within(dialog).getByText("FRX.591К.3.КБ1.3").closest("tr")!.textContent!.match(/не принято ОТК/gi)).toHaveLength(1);
  expect(dialog.textContent).not.toContain("ПЗ-");
});

it("prints the archived PDF through a frame, without an edit right", async () => {
  serve(answer);
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const dialog = await screen.findByRole("dialog");
  const issued = (await within(dialog).findByText("FRX.591К.3.КБ1.1")).closest("tr")!;
  fireEvent.click(within(issued).getByRole("button", { name: "Печать" }));
  const frame = document.querySelector<HTMLIFrameElement>(`iframe[src="${PDF}"]`);
  expect(frame).not.toBeNull();
  frame?.remove();
});

it("reissues through a window with a required reason and reloads; shows the button only when reissuable; a refusal is shown", async () => {
  const posts: Array<{ path: string; body: string }> = [];
  const card: PassportProjectCard = { ...CARD, kbs: [{ ...CARD.kbs[0], items: [
    { ...CARD.kbs[0].items[0], reissuable: true },
    { ...CARD.kbs[0].items[0], factory_number: "FRX.591К.3.КБ1.9", reissuable: false },   // выдан, но версия не по нынешнему замеру / нет права
  ] }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST") {
      posts.push({ path, body: String(init.body) });
      return posts.length === 1 ? json({ old_version: 1, new_version: 2, file_name: "x.pdf" }) : json({ detail: "Паспорта в архиве нет" }, 409);
    }
    return path.startsWith("/api/production/passports/project") ? json(card) : answer(path);
  });
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const list = await screen.findByRole("dialog", { name: "Паспорта — проект 591К.3" });
  const issued = (await within(list).findByText("FRX.591К.3.КБ1.1")).closest("tr")!;
  expect(within(within(list).getByText("FRX.591К.3.КБ1.9").closest("tr")!).queryByRole("button", { name: /Перевыпустить/ })).toBeNull();
  fireEvent.click(within(issued).getByRole("button", { name: "Перевыпустить FRX.591К.3.КБ1.1" }));
  const window1 = await screen.findByRole("dialog", { name: "Перевыпуск паспорта FRX.591К.3.КБ1.1" });
  expect(within(window1).getByRole("button", { name: "Перевыпустить" })).toBeDisabled();   // без причины нельзя
  fireEvent.change(within(window1).getByLabelText("Причина перевыпуска"), { target: { value: "Графики вне полосы" } });
  fireEvent.click(within(window1).getByRole("button", { name: "Перевыпустить" }));
  await vi.waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ path: "/api/production/vswr/tasks/t1/serials/1/passport/reissue", body: JSON.stringify({ reason: "Графики вне полосы" }) });
  await vi.waitFor(() => expect(screen.queryByRole("dialog", { name: /Перевыпуск паспорта/ })).toBeNull());
  fireEvent.click(within(issued).getByRole("button", { name: "Перевыпустить FRX.591К.3.КБ1.1" }));
  const again = await screen.findByRole("dialog", { name: "Перевыпуск паспорта FRX.591К.3.КБ1.1" });
  fireEvent.change(within(again).getByLabelText("Причина перевыпуска"), { target: { value: "Ещё раз" } });
  fireEvent.click(within(again).getByRole("button", { name: "Перевыпустить" }));
  expect(await within(again).findByRole("alert")).toHaveTextContent("Паспорта в архиве нет");
});

it("says what to do when there are no passports and shows a failure", async () => {
  serve((path) => path === "/api/production/passports" ? json({ projects: [] }) : json({}, 404));
  const { unmount } = render(<ProductionPassports />);
  expect(await screen.findByText(/Паспортов пока нет/)).toBeInTheDocument();
  unmount();
  vi.restoreAllMocks();
  serve(() => json({ detail: "Раздел закрыт" }, 403));
  render(<ProductionPassports />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Раздел закрыт");
});

it("a КБ with a batch passport shows one batch row with number, quantity, factory numbers, status and actions", async () => {
  const batchCard: PassportProjectCard = { ...CARD, kbs: [{ item: "КБ2", name: "Партия", items: [], batches: [
    { task_id: "t2", item: "КБ2", name: "Партия", number: "ПС.591К.3.КБ2.П1", quantity: 500, task_quantity: 500, numbers: "FRX.591К.3.КБ2.1 – FRX.591К.3.КБ2.500",
      status: "ready", reason: "", version: null, issued_at: null, pdf_url: "/api/production/qc/tasks/t2/batch-passport.pdf", public_url: "https://erp.example/p/x" },
  ] }] };
  serve((path) => path.startsWith("/api/production/passports/project") ? json(batchCard) : answer(path));
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const dialog = await screen.findByRole("dialog", { name: "Паспорта — проект 591К.3" });
  const table = await within(dialog).findByRole("table", { name: "Паспорта на партию" });
  const row = within(table).getByText("ПС.591К.3.КБ2.П1").closest("tr")!;
  expect(row).toHaveTextContent("500 из 500 шт");
  expect(row).toHaveTextContent("FRX.591К.3.КБ2.1 – FRX.591К.3.КБ2.500");
  expect(row).toHaveTextContent("Готов к выдаче");
  expect(within(row).getByRole("link", { name: "PDF" })).toHaveAttribute("href", "/api/production/qc/tasks/t2/batch-passport.pdf");
  expect(within(row).getByRole("button", { name: "Печать ПС.591К.3.КБ2.П1" })).toBeInTheDocument();
  expect(within(row).getByRole("link", { name: "Открыть" })).toBeInTheDocument();
});

it("an issued batch passport shows the day it was issued with, not the day of the moment", async () => {
  const batch = (own: object) => ({ task_id: "t2", item: "КБ2", name: "Партия", number: "ПС.591К.3.КБ2.П1", quantity: 5, task_quantity: 5, numbers: "",
    status: "issued" as const, reason: "", version: 1, issued_at: "2026-12-01T23:30:00+01:00", pdf_url: "", public_url: "", ...own });
  const batchCard: PassportProjectCard = { ...CARD, kbs: [{ item: "КБ2", name: "Партия", items: [], batches: [
    batch({ issued_local: "2026-12-02T01:30:00" }), batch({ task_id: "t3", number: "ПС.591К.3.КБ2.П2" })] }] };
  serve((path) => path.startsWith("/api/production/passports/project") ? json(batchCard) : answer(path));
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const table = await screen.findByRole("table", { name: "Паспорта на партию" });
  expect(within(table).getByText("ПС.591К.3.КБ2.П1").closest("tr")).toHaveTextContent("02.12.2026");
  expect(within(table).getByText("ПС.591К.3.КБ2.П2").closest("tr")).toHaveTextContent("01.12.2026");   // прежний сервер — без штампа
});

// 08.12.2026 (ревью #1260): старый «на границе» (до 04.12.2026) — одна фраза в строке по состоянию серии с сервера
// (`border_state`): новый замер разрешён — «Нужен новый замер», перемер тоже на границе — «Ждёт решения контролёра»;
// серверная причина рядом не повторяется.
it("words a legacy border item once, by the state of its series from the server", async () => {
  const border = (n: number, state: "open" | "awaiting_controller") => ({ factory_number: `FRX.591К.3.КБ1.${n}`, status: "border" as const,
    border_state: state, reason: "старый замер «на границе» (до 04.12.2026) — …", issued_at: null, version: null,
    measured_on: "2026-12-01", public_url: "", pdf_url: "" });
  serve((path) => path.startsWith("/api/production/passports/project")
    ? json({ ...CARD, kbs: [{ ...CARD.kbs[0], items: [...CARD.kbs[0].items, border(6, "open"), border(7, "awaiting_controller")] }] })
    : answer(path));
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const dialog = await screen.findByRole("dialog", { name: "Паспорта — проект 591К.3" });
  const open = (await within(dialog).findByText("FRX.591К.3.КБ1.6")).closest("tr")!;
  const awaiting = within(dialog).getByText("FRX.591К.3.КБ1.7").closest("tr")!;
  expect(open).toHaveTextContent("Нужен новый замер");
  expect(awaiting).toHaveTextContent("Ждёт решения контролёра");
  expect(awaiting.textContent).not.toMatch(/нужен/i);
  for (const row of [open, awaiting]) expect(row.textContent).not.toMatch(/на границе/i);
});

it("finds a project by a factory number of its items", async () => {
  serve(answer);
  render(<ProductionPassports />);
  await screen.findByText("591К.3");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "FRX.591К.3.КБ1.2" } });
  expect(await screen.findByText("591К.3")).toBeTruthy();
  expect(screen.queryByText("Ничего не найдено")).toBeNull();
});

// Обход 26.12.2026: 5 своих строк и партия из 3 изделий — это 8 изделий, а не 6 «строк».
it("counts items, not table rows, next to the КБ name", async () => {
  const kb = CARD.kbs[0];
  const mixed: PassportProjectCard = { ...CARD, kbs: [{ ...kb, batches: [{ task_id: "t2", item: kb.item, name: "", number: "ПС.П1", quantity: 3, task_quantity: 8, numbers: "1, 5–6",
    status: "ready", reason: "", version: null, issued_at: null, pdf_url: "/x.pdf", public_url: "" }] }] };
  serve((path) => path.startsWith("/api/production/passports/project") ? json(mixed) : answer(path));
  render(<ProductionPassports />);
  fireEvent.click(await screen.findByText("591К.3"));
  const dialog = await screen.findByRole("dialog", { name: "Паспорта — проект 591К.3" });
  expect(await within(dialog).findByTitle("Изделий в строках ниже")).toHaveTextContent(`${kb.items.length + 3} шт`);
});
