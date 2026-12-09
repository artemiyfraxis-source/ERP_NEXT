import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { drawingsPrintApi, ProjectPrintWindow, type DrawingsView } from "./ProjectPrintWindow";
import type { DocumentPrint } from "./warehouseDevicesApi";

afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });

const VIEW: DrawingsView = {
  project: "663К.2",
  limits: { sheets: 600, jobs: 10, per_job: 100 },
  default: { machine_id: "pc-sklad", printer: "Pantum -Printer" },
  printers: [{ machine_id: "pc-otk", pc: "OTK-PC", printer: "Canon LBP" }, { machine_id: "pc-sklad", pc: "SKLAD-PC", printer: "Pantum -Printer" }],
  assemblies: [
    { index: "КБ1", name: "Жгут", files: [
      { id: "a", name: "СБ.pdf", pages: 2, sizes: "А3 · А4", printable: true, reason: "" },
      { id: "b", name: "Э4.pdf", pages: 1, sizes: "А4", printable: true, reason: "" }] },
    { index: "КБ2", name: "", files: [
      { id: "c", name: "СБ.pdf", pages: 3, sizes: "А3", printable: true, reason: "" },
      { id: "d", name: "схема.dwg", pages: 0, sizes: "", printable: false, reason: "Не PDF — печатаются только PDF" }] },
  ],
};
const JOB: DocumentPrint = { id: "j1", title: "Чертежи 663К.2 · КБ1–КБ2", source: "upload", color: false, pages: 6, copies: 1,
  printer: "Pantum -Printer", status: "pending", error: "", by: "Мастер", at: "2026-12-09T14:00:00+03:00", finished_at: null };

it("ticks every printable file, counts the total live and prints with the chosen options", async () => {
  vi.spyOn(drawingsPrintApi, "view").mockResolvedValue(VIEW);
  const print = vi.spyOn(drawingsPrintApi, "print").mockResolvedValue({ jobs: [JOB], files: 3, sheets: 6 });
  render(<ProjectPrintWindow project="663К.2" close={() => {}} />);
  expect(await screen.findByText("3 файла · 6 листов")).toBeTruthy();
  expect((screen.getByLabelText("Принтер") as HTMLSelectElement).value).toBe("pc-sklad\nPantum -Printer");
  expect((screen.getByLabelText("КБ2 схема.dwg") as HTMLInputElement).disabled).toBe(true);
  expect(screen.getByText("Не PDF — печатаются только PDF")).toBeTruthy();

  fireEvent.click(screen.getByLabelText("КБ2 целиком"));
  expect(screen.getByText("2 файла · 3 листа")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Копий"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("radio", { name: "Как в файле" }));
  fireEvent.click(screen.getByRole("button", { name: "Печатать 6 листов" }));
  await waitFor(() => expect(print).toHaveBeenCalledTimes(1));
  const [, body] = print.mock.calls[0];
  expect(body).toMatchObject({ document_ids: ["a", "b"], machine_id: "pc-sklad", printer: "Pantum -Printer", paper: "original",
    copies: 2, color: false });
  expect(await screen.findByText("В очереди")).toBeTruthy();
});

it("shows a bad copies value and a printer refusal under their fields and retries with the same key", async () => {
  vi.spyOn(drawingsPrintApi, "view").mockResolvedValue(VIEW);
  const print = vi.spyOn(drawingsPrintApi, "print").mockRejectedValue(new Error("МФУ сейчас не на связи — проверьте, что МФУ и ПК включены"));
  render(<ProjectPrintWindow project="663К.2" close={() => {}} />);
  await screen.findByText("3 файла · 6 листов");
  fireEvent.change(screen.getByLabelText("Копий"), { target: { value: "60" } });
  expect(screen.getByText("Копий — от 1 до 50")).toBeTruthy();
  expect((screen.getByRole("button", { name: /^Печатать/ }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Копий"), { target: { value: "1" } });
  fireEvent.click(screen.getByRole("button", { name: "Печатать 6 листов" }));
  expect(await screen.findByText("МФУ сейчас не на связи — проверьте, что МФУ и ПК включены")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Печатать 6 листов" }));
  await waitFor(() => expect(print).toHaveBeenCalledTimes(2));
  expect(print.mock.calls[1][1].idempotency_key).toBe(print.mock.calls[0][1].idempotency_key);
});

it("follows the queue: a pending job can be cancelled, a printer error shows the agent's text", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.spyOn(drawingsPrintApi, "view").mockResolvedValue(VIEW);
  const second = { ...JOB, id: "j2", title: "Чертежи 663К.2 · КБ2 · часть 2 из 2" };
  vi.spyOn(drawingsPrintApi, "print").mockResolvedValue({ jobs: [JOB, second], files: 3, sheets: 6 });
  vi.spyOn(drawingsPrintApi, "job").mockImplementation(async (_project, id) => (id === "j1"
    ? { ...JOB, status: "failed", error: "Нет бумаги в лотке" } : second));
  const cancel = vi.spyOn(drawingsPrintApi, "cancel").mockResolvedValue({ ...second, status: "cancelled", error: "Отменено" });
  render(<ProjectPrintWindow project="663К.2" close={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "Печатать 6 листов" }));
  expect(await screen.findAllByRole("button", { name: "Отменить" })).toHaveLength(2);
  await act(async () => { vi.advanceTimersByTime(3100); });
  expect(await screen.findByText("Ошибка принтера")).toBeTruthy();
  expect(screen.getByText("Нет бумаги в лотке")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
  await waitFor(() => expect(cancel).toHaveBeenCalledWith("663К.2", "j2"));
  expect(await screen.findByText("Отменено")).toBeTruthy();
});

it("says plainly when no printer is online", async () => {
  vi.spyOn(drawingsPrintApi, "view").mockResolvedValue({ ...VIEW, printers: [], default: null });
  render(<ProjectPrintWindow project="663К.2" close={() => {}} />);
  expect(await screen.findByText("Ни один принтер документов сейчас не на связи — включите ПК с МФУ")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Печатать 6 листов" }) as HTMLButtonElement).disabled).toBe(true);
});

it("refuses more than the per-request ceiling live, with the reason next to the disabled button", async () => {
  const big = { ...VIEW, assemblies: VIEW.assemblies.map((assembly) => ({ ...assembly,
    files: assembly.files.map((file) => (file.id === "c" ? { ...file, pages: 300 } : file)) })) };
  vi.spyOn(drawingsPrintApi, "view").mockResolvedValue(big);
  render(<ProjectPrintWindow project="663К.2" close={() => {}} />);
  await screen.findByText("3 файла · 303 листа");
  fireEvent.change(screen.getByLabelText("Копий"), { target: { value: "2" } });
  expect(screen.getByText("Слишком много за один раз: 606 листов. Печатайте частями до 600 листов (например, по КБ)")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Печатать 606 листов" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Копий"), { target: { value: "1" } });
  expect(screen.queryByText(/Слишком много/)).toBeNull();
  expect((screen.getByRole("button", { name: "Печатать 303 листа" }) as HTMLButtonElement).disabled).toBe(false);
});

it("cannot be closed while the print request is in flight, and can be after the answer", async () => {
  vi.spyOn(drawingsPrintApi, "view").mockResolvedValue(VIEW);
  let answer: (value: { jobs: DocumentPrint[]; files: number; sheets: number }) => void = () => {};
  vi.spyOn(drawingsPrintApi, "print").mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  const close = vi.fn();
  render(<ProjectPrintWindow project="663К.2" close={close} />);
  fireEvent.click(await screen.findByRole("button", { name: "Печатать 6 листов" }));
  const cross = await screen.findByRole("button", { name: "Закрыть" });
  expect((cross as HTMLButtonElement).disabled).toBe(true);
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(close).not.toHaveBeenCalled();
  await act(async () => { answer({ jobs: [JOB], files: 3, sheets: 6 }); });
  await screen.findByText("В очереди");
  fireEvent.click(screen.getAllByRole("button", { name: "Закрыть" })[0]);
  expect(close).toHaveBeenCalledTimes(1);
});
