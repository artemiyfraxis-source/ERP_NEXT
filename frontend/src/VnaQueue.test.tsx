import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as queueApi from "./vnaQueueApi";
import VnaQueue, { EMPTY_QUEUE_TEXT } from "./VnaQueue";
import type { VnaQueue as Queue, VnaQueueTask } from "./vnaQueueApi";

const unit = (position: number, extra: Partial<queueApi.VnaQueueUnit> = {}): queueApi.VnaQueueUnit => ({
  serial_id: `serial-${position}`, position, factory_number: `FRX.831К.КБ2.${position}`, verdict: "none", verdict_name: "нет замера",
  measured_at: null, ...extra,
});
const task = (kb: string, waiting: number, total: number, extra: Partial<VnaQueueTask> = {}): VnaQueueTask => ({
  task_id: `task-${kb}`, number: "ПЗ-0001", project: "831К", kb, name: "SMA–SMA, RG316", quantity: total, state: "ok", state_text: "",
  norm_text: "≤ 1,35 до 6 ГГц", control_text: "каждое изделие", waiting, total,
  units: Array.from({ length: Math.min(waiting, 3) }, (_, index) => unit(index + 1)), units_more: Math.max(0, waiting - 3), ...extra,
});
const queue = (extra: Partial<Queue> = {}): Queue => ({ generated_at: "2026-12-21T09:00:00+01:00", waiting_total: 0, tasks: [], instruments: [], ...extra });

vi.mock("./vnaQueueApi", async (importActual) => ({ ...(await importActual<typeof import("./vnaQueueApi")>()), loadVnaQueue: vi.fn() }));
const load = vi.mocked(queueApi.loadVnaQueue);
beforeEach(() => { load.mockReset(); });
afterEach(() => vi.restoreAllMocks());

describe("VnaQueue", () => {
  it("показывает загрузку, потом пустую очередь одной полезной строкой", async () => {
    load.mockResolvedValue(queue());
    render(<VnaQueue onTake={vi.fn()} />);
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: EMPTY_QUEUE_TEXT })).toBeInTheDocument();
    expect(screen.queryByText(/Ждут замера/)).toBeNull();   // одна строка, а не «0 изделий» над «очередь пуста»
  });

  it("показывает ошибку с «Повторить», и повтор читает мимо кэша", async () => {
    load.mockRejectedValueOnce(new TypeError("offline")).mockResolvedValueOnce(queue({ tasks: [task("КБ2", 4, 6)], waiting_total: 4 }));
    render(<VnaQueue onTake={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи с ERP");
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("4 из 6")).toBeInTheDocument();
    expect(load).toHaveBeenLastCalledWith(true);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ответ без списков (старый сервер) — пустая очередь, окно стенда не падает", async () => {
    load.mockResolvedValue({} as never);
    render(<VnaQueue onTake={() => {}} />);
    expect(await screen.findByText(EMPTY_QUEUE_TEXT)).toBeInTheDocument();
  });

  it("одна строка на КБ: заголовок со счётом, «ждут N из M», норма словами ЭТК", async () => {
    load.mockResolvedValue(queue({ waiting_total: 14, tasks: [task("КБ2", 4, 6), task("КБ1", 8, 8, { norm_text: "≤ 1,40 до 3 ГГц" })] }));
    render(<VnaQueue onTake={vi.fn()} />);
    expect(await screen.findByText("Ждут замера: 14 изделий")).toBeInTheDocument();
    const row = screen.getByText("831К, КБ2").closest("tr") as HTMLElement;
    expect(within(row).getByText("4 из 6")).toBeInTheDocument();
    expect(within(row).getByText("≤ 1,35")).toBeInTheDocument();
    expect(within(row).getByText("до 6 ГГц")).toBeInTheDocument();
    expect(screen.getByText("≤ 1,40")).toBeInTheDocument();
  });

  it("«Взять» в строке берёт первое неизмеренное изделие КБ и только вызывает onTake", async () => {
    const onTake = vi.fn();
    load.mockResolvedValue(queue({ waiting_total: 4, tasks: [task("КБ2", 4, 6)] }));
    render(<VnaQueue onTake={onTake} />);
    fireEvent.click(await screen.findByRole("button", { name: "Взять первое изделие 831К, КБ2" }));
    expect(onTake).toHaveBeenCalledExactlyOnceWith("task-КБ2", "serial-1");
  });

  it("раскрывается до строк изделий: номер, вердикт, время, «Взять» на каждое; «и ещё N»", async () => {
    const onTake = vi.fn();
    const rows = [unit(1, { verdict: "fail", verdict_name: "не годен", measured_at: "2026-12-21T11:12:00+01:00" }), unit(2), unit(3)];
    load.mockResolvedValue(queue({ waiting_total: 5, tasks: [task("КБ2", 5, 6, { units: rows, units_more: 2 })] }));
    render(<VnaQueue onTake={onTake} />);
    fireEvent.click(await screen.findByRole("button", { name: "Изделия 831К, КБ2" }));
    const first = screen.getByText("FRX.831К.КБ2.1").closest("tr") as HTMLElement;
    expect(within(first).getByText("не годен")).toBeInTheDocument();
    expect(within(first).getByText(/^21\.12 \d{2}:\d{2}$/)).toBeInTheDocument();
    expect(screen.getByText("и ещё 2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Взять FRX.831К.КБ2.3" }));
    expect(onTake).toHaveBeenCalledWith("task-КБ2", "serial-3");
    fireEvent.click(screen.getByRole("button", { name: "Изделия 831К, КБ2" }));
    expect(screen.queryByText("FRX.831К.КБ2.1")).toBeNull();
  });

  it("задание с непрочитанной ЭТК не спрятано, но без счёта и без «Взять»", async () => {
    load.mockResolvedValue(queue({ tasks: [task("КБ3", 0, 0, { state: "etk_unread", waiting: null, total: null, norm_text: null, units: [], units_more: 0 })] }));
    render(<VnaQueue onTake={vi.fn()} />);
    const row = (await screen.findByText("831К, КБ3")).closest("tr") as HTMLElement;
    expect(within(row).getByText("ЭТК не прочитана")).toBeInTheDocument();
    expect(within(row).queryByRole("button")).toBeNull();
  });

  it("группа «СИ на контроль»: номер, артикул, зав. №, срок и состояние; номер СИ — кнопка «Проверить», когда есть обработчик", async () => {
    const onTakeInstrument = vi.fn();
    load.mockResolvedValue(queue({ instruments: [
      { instrument_id: "i1", inventory_number: "СИ.006", article: "ADP1A-35M-35F", name: "Переход", serial_number: "ABC-1", due_on: "2027-11-16", matings_left: 0, state: "overdue", line: "контроль просрочен" },
      { instrument_id: "i2", inventory_number: "СИ.007", article: null, name: "Переход", serial_number: null, due_on: null, matings_left: 4, state: "soon", line: "" },
    ] }));
    const { unmount } = render(<VnaQueue onTake={vi.fn()} />);
    const row = (await screen.findByText("СИ.006")).closest("tr") as HTMLElement;
    for (const text of ["ADP1A-35M-35F", "ABC-1", "16.11.2027", "просрочен"]) expect(within(row).getByText(text)).toBeInTheDocument();
    expect(screen.getByText("СИ на контроль: 2")).toBeInTheDocument();
    expect(screen.getByText(EMPTY_QUEUE_TEXT)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Проверить/ })).toBeNull();
    unmount();
    render(<VnaQueue onTake={vi.fn()} onTakeInstrument={onTakeInstrument} />);
    fireEvent.click(await screen.findByRole("button", { name: "Проверить СИ.006" }));
    expect(onTakeInstrument).toHaveBeenCalledWith("i1");
  });

  it("читает при открытии и при возврате в окно из кэша, а после замера — мимо кэша; без таймера", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      load.mockResolvedValue(queue());
      const { rerender } = render(<VnaQueue onTake={vi.fn()} measuredStamp={null} />);
      await waitFor(() => expect(load).toHaveBeenCalledTimes(1));
      expect(load).toHaveBeenLastCalledWith(false);
      act(() => { window.dispatchEvent(new Event("focus")); });
      expect(load).toHaveBeenCalledTimes(2);
      expect(load).toHaveBeenLastCalledWith(false);
      act(() => { vi.advanceTimersByTime(10 * 60_000); });
      expect(load).toHaveBeenCalledTimes(2);
      rerender(<VnaQueue onTake={vi.fn()} measuredStamp="замер-1" />);
      await waitFor(() => expect(load).toHaveBeenCalledTimes(3));
      expect(load).toHaveBeenLastCalledWith(true);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("loadVnaQueue", () => {
  it("держит ответ минуту, force читает заново, параллельные вызовы делят запрос", async () => {
    const real = await vi.importActual<typeof import("./vnaQueueApi")>("./vnaQueueApi");
    real.resetVnaQueueCache();
    vi.useFakeTimers();
    try {
      const fetched = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
        new Response(JSON.stringify(queue()), { status: 200, headers: { "Content-Type": "application/json" } }));
      await Promise.all([real.loadVnaQueue(), real.loadVnaQueue()]);
      expect(fetched).toHaveBeenCalledTimes(1);
      await real.loadVnaQueue();
      expect(fetched).toHaveBeenCalledTimes(1);
      vi.setSystemTime(Date.now() + real.VNA_QUEUE_CACHE_MS + 1);
      await real.loadVnaQueue();
      expect(fetched).toHaveBeenCalledTimes(2);
      await real.loadVnaQueue(true);
      expect(fetched).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
      real.resetVnaQueueCache();
    }
  });
});
