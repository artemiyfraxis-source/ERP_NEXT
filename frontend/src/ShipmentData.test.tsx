import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, shippingApi, type Shipment } from "./api";
import { attachUpdFile, Readiness, readinessItems, ShipmentDataWindow, ShipmentHistoryForm } from "./ShipmentData";

vi.mock("./ScanAgent", () => ({
  useScanAgent: () => ({ begin: async () => null, dialogs: () => null }),
  ScanDeviceLine: () => null,
}));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const source = { receiver: "Организация", phone: "+7 900", shipping_point: "Москва", carrier: "СДЭК", terms: "ДОСТАВКА ТК", upd_type: "ЭДО", upd_number: "123",
  missing_data: [], missing_ship: ["трек-номер"], ready_for_track: true, ready_to_ship: false, track_number: "" };

describe("Readiness", () => {
  it("shows one readiness result and the actual missing list without green field pills", () => {
    render(<Readiness source={source} gaps={["телефон получателя", "№ УПД"]} />);
    expect(screen.getByText("телефон получателя, № УПД")).toBeInTheDocument();
    expect(screen.getAllByText("Ждёт данных менеджера")).toHaveLength(1);
    expect(screen.queryByText("Организация")).not.toBeInTheDocument();
  });
  it("does not ask our courier for a track when server readiness is true", () => {
    render(<Readiness source={{ ...source, carrier: "Курьер (наш)", track_required: false, ready_to_ship: true, missing_ship: [] }} gaps={[]} withTrack />);
    expect(screen.getByText("Готово к отгрузке")).toBeInTheDocument();
    expect(screen.queryByText("Ждёт трек от склада")).not.toBeInTheDocument();
  });
  it("manager data ready still asks the warehouse for a track instead of promising dispatch readiness", () => {
    render(<Readiness source={source} gaps={[]} />);
    expect(screen.queryByText("Готово к отгрузке")).not.toBeInTheDocument();
    expect(screen.getByText("Ждёт трек от склада")).toBeInTheDocument();
  });
  it("retains real manager blockers and accepts full readiness only after the server reply", () => {
    const view = render(<Readiness source={source} gaps={["телефон получателя"]} />);
    expect(screen.getByText("Ждёт данных менеджера")).toHaveAttribute("title", "Не хватает: телефон получателя");
    view.rerender(<Readiness source={{ ...source, ready_to_ship: true, missing_ship: [], track_number: "TR-1" }} gaps={[]} />);
    expect(screen.getByText("Готово к отгрузке")).toBeInTheDocument();
  });
  it("does not claim dispatch ready when the server gate is false and there is another warehouse blocker", () => {
    render(<Readiness source={{ ...source, missing_ship: ["разрешение на отгрузку без УПД"] }} gaps={[]} />);
    expect(screen.queryByText("Готово к отгрузке")).not.toBeInTheDocument();
  });
  it("track-only gaps stay a warehouse step when the shared strip includes the track chip", () => {
    render(<Readiness source={source} gaps={["трек-номер"]} withTrack />);
    expect(screen.queryByText("Ждёт данных менеджера")).not.toBeInTheDocument();
    expect(screen.getByText("Ждёт трек от склада")).toBeInTheDocument();
  });
  it("complete project data without server dispatch readiness only confirms that the data is entered", () => {
    const { ready_to_ship: _ready, missing_ship: _missing, ...project } = source;
    render(<Readiness source={project} gaps={[]} />);
    expect(screen.queryByText("Готово к отгрузке")).not.toBeInTheDocument();
    expect(screen.getByText("Данные внесены")).toBeInTheDocument();
  });
  it("explicit track-only gaps work even without the optional shipment fields", () => {
    const { ready_to_ship: _ready, missing_ship: _missing, ...project } = source;
    render(<Readiness source={project} gaps={["трек-номер"]} />);
    expect(screen.getByText("Ждёт трек от склада")).toBeInTheDocument();
  });
});

describe("ShipmentDataWindow read-only mode", () => {
  const shipment: Shipment = {
    id: "s1", number: "ОТГ-20261102-01", version: 4, created_at: "2026-11-02T09:00:00", status: "Упакована",
    customer: "ООО «ТСР»", receiver: "Иван Петров", shipping_point: "Москва, ул. Заводская, 1", contact: "",
    phone: "+7 900 111-22-33", terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: "2026-11-03",
    upd_type: "ЭДО", upd_number: "518", upd_date: "2026-11-01", upd_url: "/api/shipping/files/f1",
    pl_number: "PL713К.4-1", dn_number: "DN713К.4-1", track_number: "", packed_at: "2026-11-02", shipped_at: null,
    manager: "Менеджер", note: "Позвонить заранее", tk_note: "", places: 1, weight: "", boxes: [], inherited: [],
    missing_data: [], missing_ship: ["трек-номер"], ready_for_track: true, ready_to_ship: false,
    lines: [{ id: "l1", good_id: "g1", project: "713К.4", item_index: "КБ2", article: "", name: "Жгут",
      requested: "500", picked: "500", shortage: "0", unit: "шт", grn: "ГП.26.0000001" }],
  };

  it("blocks every shipment mutation and has no save action", () => {
    const head = vi.spyOn(shippingApi, "head");
    const documents = vi.spyOn(shippingApi, "documents");
    const applyUpdScan = vi.spyOn(shippingApi, "applyUpdScan");
    const onSaved = vi.fn();
    render(<ShipmentDataWindow shipment={shipment} stage="packed" canEdit={false} close={() => undefined} onSaved={onSaved} />);

    for (const label of ["Организация", "Получатель", "Телефон", "Адрес доставки", "Комментарий для склада", "№ УПД"]) {
      expect(screen.getByLabelText(label)).toHaveAttribute("readonly");
    }
    for (const label of ["Способ доставки", "Перевозчик", "Тип УПД", "Дата УПД"]) {
      expect(screen.getByLabelText(label)).toBeDisabled();
    }
    expect(screen.getByRole("link", { name: "Файл ЭДО · открыть" })).toHaveAttribute("href", shipment.upd_url);
    expect(screen.queryByLabelText("Файл УПД")).not.toBeInTheDocument();
    for (const action of ["Сканировать", "Файл…", "Убрать файл", "Сохранить"]) {
      expect(screen.queryByRole("button", { name: action })).not.toBeInTheDocument();
    }

    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(head).not.toHaveBeenCalled();
    expect(documents).not.toHaveBeenCalled();
    expect(applyUpdScan).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it.each(["ЭДО", "БЕЗ УПД"] as const)("refreshes snapshot delivery and always asks for reprinting: %s", async (upd_type) => {
    const saved = vi.fn();
    const head = vi.spyOn(shippingApi, "head").mockResolvedValue({ shipment: { ...shipment, version: 5, receiver: "Новый получатель", shipping_point: "Тула", upd_type, delivery_snapshot_at: "2026-11-16T12:00:00" } });
    render(<ShipmentDataWindow shipment={{ ...shipment, delivery_snapshot_at: "2026-11-02T09:00:00" }} canEdit close={vi.fn()} onSaved={saved} />);
    expect(screen.getByText("Доставка закреплена за этой отправкой")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Взять данные КБ" }));
    expect(await screen.findByText("Доставка обновлена")).toHaveClass("success-banner");
    expect(screen.getByText("Перепечатайте этикетки и документы").closest(".warning-inline")).toBeInTheDocument();
    expect(head).toHaveBeenCalledWith("s1", { version: 4, refresh_delivery: true });
    expect(screen.getByLabelText("Организация")).toHaveValue("Новый получатель");
    expect(saved).toHaveBeenCalled();
  });

  const historical = { ...shipment, status: "Закрыта", shipped_at: "2026-10-25", track_number: "TRK-42" };
  it("отправка старше 30 дней: «Исправления позиций» говорят, как исправить; недавняя и неотгруженная — молчат", () => {
    const day = (ago: number) => new Date(Date.now() - ago * 86_400_000).toISOString().slice(0, 10);
    for (const [value, shown] of [[{ ...historical, shipped_at: day(45) }, true], [{ ...historical, shipped_at: day(3) }, false], [shipment, false]] as const) {
      const view = render(<ShipmentDataWindow shipment={value} canEdit={false} close={() => undefined} onSaved={() => undefined} />);
      const hint = screen.queryByText("Отправка старше 30 дней: позицию в ней исправляет руководитель командной строкой на сервере.");
      if (shown) expect(hint).toBeInTheDocument(); else expect(hint).toBeNull();
      view.unmount();
    }
  });
  it("saves only the edited recipient in the shipment head", async () => {
    const head = vi.spyOn(shippingApi, "head").mockResolvedValue({ shipment: { ...shipment, contact: "Петров", version: 5 } });
    const close = vi.fn();
    render(<ShipmentDataWindow shipment={shipment} stage="packed" close={close} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(close).toHaveBeenCalled());
    expect(head).toHaveBeenCalledWith(shipment.id, { version: 4, contact: "Петров" });
  });
  it("keeps the window open and shows the server warning when the head answer says a pickup does not store carrier and address", async () => {
    vi.spyOn(shippingApi, "head").mockResolvedValue({ shipment: { ...shipment, contact: "Петров", version: 5 }, warnings: ["Самовывоз: перевозчик и адрес не сохраняются"] });
    const close = vi.fn(); const saved = vi.fn();
    render(<ShipmentDataWindow shipment={shipment} stage="packed" close={close} onSaved={saved} />);
    fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("Сохранено")).toHaveClass("success-banner");
    expect(screen.getByText("Самовывоз: перевозчик и адрес не сохраняются").closest(".warning-inline")).toBeInTheDocument();
    expect(saved).toHaveBeenCalled(); expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Закрыть" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отмена" })).toBeNull();
  });
  function openCorrection() {
    fireEvent.click(screen.getByRole("button", { name: "Исправить историю" }));
    fireEvent.click(screen.getByLabelText("Исправить Телефон"));
    fireEvent.click(screen.getByRole("button", { name: "Очистить Телефон" }));
    fireEvent.change(screen.getByLabelText("Причина исправления"), { target: { value: "Ошибка переноса" } });
    fireEvent.change(screen.getByLabelText("Источник правильных данных"), { target: { value: "Накладная 42" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить исправление" }));
  }

  it.each([undefined, false])("denies correction by default and keeps closed fields read-only: %s", (canCorrectHistory) => {
    render(<ShipmentDataWindow shipment={historical} canCorrectHistory={canCorrectHistory} close={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Исправить историю" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Способ доставки")).toBeDisabled();
    expect(screen.getByLabelText("Тип УПД")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
  });

  it("previews and submits only explicitly changed historical fields with evidence and version", async () => {
    const correction = vi.spyOn(shippingApi, "correctHistory").mockResolvedValue({ shipment: { ...historical, phone: "", version: 5 } });
    const head = vi.spyOn(shippingApi, "head");
    const documents = vi.spyOn(shippingApi, "documents");
    const close = vi.fn();
    render(<ShipmentDataWindow shipment={historical} canCorrectHistory close={close} onSaved={vi.fn()} />);
    openCorrection();
    expect(screen.getByText(/713К\.4 · КБ2 · PL713К\.4-1/)).toBeInTheDocument();
    expect(screen.getByText(/25.10.2026/)).toBeInTheDocument();
    expect(screen.getByText("Будет очищено")).toBeInTheDocument();
    expect(screen.getByText(historical.phone)).toBeInTheDocument();
    expect(correction).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Записать исправление" }));
    await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
    expect(correction).toHaveBeenCalledWith(historical.id, { version: 4, reason: "Ошибка переноса", source: "Накладная 42", phone: "" });
    expect(head).not.toHaveBeenCalled();
    expect(documents).not.toHaveBeenCalled();
  });

  it("requires reloading and reviewing after a conflict without retrying automatically", async () => {
    const correction = vi.spyOn(shippingApi, "correctHistory").mockRejectedValue(new ApiError("Отгрузка изменилась", 409));
    const reload = vi.spyOn(shippingApi, "shipments").mockResolvedValue({ shipments: [{ ...historical, phone: "Другой телефон", version: 9 }] });
    render(<ShipmentDataWindow shipment={historical} canCorrectHistory close={vi.fn()} onSaved={vi.fn()} />);
    openCorrection();
    fireEvent.click(screen.getByRole("button", { name: "Записать исправление" }));
    expect(await screen.findByRole("button", { name: "Загрузить актуальную отправку" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Записать исправление" })).toBeDisabled();
    expect(correction).toHaveBeenCalledTimes(1);
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Загрузить актуальную отправку" }));
    await waitFor(() => expect(screen.getByLabelText("Новое значение: Телефон")).toHaveValue("Другой телефон"));
    expect(screen.getByLabelText("Исправить Телефон")).not.toBeChecked();
    expect(screen.queryByRole("button", { name: "Записать исправление" })).not.toBeInTheDocument();
    expect(correction).toHaveBeenCalledTimes(1);
  });

  it("keeps shipped UPD completion available without ordinary header changes", async () => {
    const head = vi.spyOn(shippingApi, "head");
    const documents = vi.spyOn(shippingApi, "documents").mockResolvedValue({ shipment: { ...historical, status: "Отгружена", version: 5 } });
    render(<ShipmentDataWindow shipment={{ ...historical, status: "Отгружена" }} close={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Способ доставки")).toBeDisabled();
    fireEvent.change(screen.getByLabelText("№ УПД"), { target: { value: "УПД-42" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(documents).toHaveBeenCalled());
    expect(head).not.toHaveBeenCalled();
    expect(documents.mock.calls[0][1]).toMatchObject({ upd_number: "УПД-42", track_number: "TRK-42" });
  });

  it("does not offer correction for active or cancelled shipments even with capability", () => {
    const view = render(<ShipmentDataWindow shipment={shipment} canCorrectHistory close={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Исправить историю" })).not.toBeInTheDocument();
    view.rerender(<ShipmentDataWindow shipment={{ ...shipment, status: "Отменена" }} canCorrectHistory close={vi.fn()} onSaved={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Исправить историю" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
  });

  it("requires actual selected changes and nonblank evidence before preview", () => {
    render(<ShipmentDataWindow shipment={historical} canCorrectHistory close={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Исправить историю" }));
    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(screen.getByRole("alert")).toHaveTextContent("Выберите поля и внесите исправления");
    fireEvent.click(screen.getByLabelText("Исправить Телефон"));
    fireEvent.change(screen.getByLabelText("Новое значение: Телефон"), { target: { value: "new" } });
    fireEvent.change(screen.getByLabelText("Причина исправления"), { target: { value: " " } });
    fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
    expect(screen.getByRole("alert")).toHaveTextContent("Укажите причину");
    expect(screen.getByLabelText("Причина исправления")).toHaveFocus();
    expect(screen.queryByRole("button", { name: "Записать исправление" })).not.toBeInTheDocument();
  });

  it("самовывоз: в исправлении истории нет адреса и перевозчика, у доставки ТК — есть", () => {
    const names = () => screen.getAllByRole("checkbox").map((input) => input.getAttribute("aria-label"));
    render(<ShipmentDataWindow shipment={{ ...historical, terms: "САМОВЫВОЗ", carrier: "", shipping_point: "" }} canCorrectHistory close={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Исправить историю" }));
    expect(names()).toEqual(["Исправить Организация", "Исправить Получатель", "Исправить Телефон", "Исправить Трек-номер"]);
    cleanup();
    render(<ShipmentDataWindow shipment={{ ...historical, terms: "ДОСТАВКА ТК" }} canCorrectHistory close={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Исправить историю" }));
    expect(names()).toContain("Исправить Адрес доставки");
    expect(names()).toContain("Исправить Перевозчик");
  });

  it("форма истории живёт и без своего окна: сообщает, есть ли несохранённое", async () => {
    vi.spyOn(shippingApi, "correctHistory").mockResolvedValue({ shipment: { ...historical, version: 5 } });
    const state = vi.fn();
    render(<ShipmentHistoryForm shipment={historical} close={vi.fn()} onSaved={async () => undefined} onState={state} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(state).toHaveBeenLastCalledWith({ dirty: false, busy: false });
    fireEvent.click(screen.getByLabelText("Исправить Телефон"));
    expect(state).toHaveBeenLastCalledWith({ dirty: true, busy: false });
    fireEvent.click(screen.getByRole("button", { name: "Очистить Телефон" }));
    fireEvent.change(screen.getByLabelText("Причина исправления"), { target: { value: "Ошибка" } });
    fireEvent.change(screen.getByLabelText("Источник правильных данных"), { target: { value: "Накладная" } });
    fireEvent.click(screen.getByRole("button", { name: "Проверить исправление" }));
    fireEvent.click(screen.getByRole("button", { name: "Записать исправление" }));
    await screen.findByText("Исправление истории сохранено.");
    await waitFor(() => expect(state).toHaveBeenLastCalledWith({ dirty: false, busy: false }));
  });

  it("Esc с набранным спрашивает — и в данных отправки, и в исправлении истории; ничего не введено — закрывает", () => {
    const close = vi.fn();
    const ask = () => screen.queryByRole("dialog", { name: "Закрыть без сохранения?" });
    render(<ShipmentDataWindow shipment={historical} canCorrectHistory close={close} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Исправить историю" }));
    fireEvent.change(screen.getByLabelText("Причина исправления"), { target: { value: "Ошибка" } });
    fireEvent.keyDown(screen.getByRole("dialog", { name: /Исправление истории/ }), { key: "Escape" });
    expect(ask()).toBeInTheDocument();
    cleanup();
    render(<ShipmentDataWindow shipment={shipment} stage="packed" close={close} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Получатель"), { target: { value: "Петров" } });
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(ask()).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
    cleanup();
    for (const stored of [shipment, { ...shipment, terms: null, carrier: "Самовывоз" }]) {  // старая запись без условия — не «набранное»
      render(<ShipmentDataWindow shipment={stored} stage="packed" close={close} onSaved={vi.fn()} />);
      fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
      expect(ask()).toBeNull();
      cleanup();
    }
    expect(close).toHaveBeenCalledTimes(2);
  });

  it("старая отправка без условий: правка комментария их не шлёт; причина незакрытия — жёлтой плашкой и после сохранения №", async () => {
    const head = vi.spyOn(shippingApi, "head").mockResolvedValue({ shipment: { ...shipment, terms: null, carrier: "Самовывоз", note: "x", version: 5 } });
    render(<ShipmentDataWindow shipment={{ ...shipment, terms: null, carrier: "Самовывоз" }} stage="packed" close={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Комментарий для склада"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(head).toHaveBeenCalledWith(shipment.id, { version: 4, note: "x" }));
    cleanup();
    const why = "Нельзя закрыть: приложенный файл — не УПД. Замените его на PDF, фото или файл ЭДО";
    const left = { ...historical, status: "Отгружена", upd_number: "" } as Shipment;
    vi.spyOn(shippingApi, "documents").mockResolvedValue({ shipment: { ...left, upd_number: "УПД-42", version: 5, not_closed_why: why } as Shipment });
    const close = vi.fn();
    render(<ShipmentDataWindow shipment={left} close={close} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("№ УПД"), { target: { value: "УПД-42" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect((await screen.findByText(why)).closest(".warning-inline")).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
  });

  it("старая отправка: способ доставки тронули — условие уходит, даже если выбрали то же «Самовывоз»", async () => {
    const head = vi.spyOn(shippingApi, "head").mockResolvedValue({ shipment: { ...shipment, terms: "САМОВЫВОЗ", carrier: "", version: 5 } });
    render(<ShipmentDataWindow shipment={{ ...shipment, terms: null, carrier: "Самовывоз", shipping_point: "" }} stage="packed" close={vi.fn()} onSaved={vi.fn()} />);
    for (const value of ["ДОСТАВКА ТК", "САМОВЫВОЗ"]) fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(head).toHaveBeenCalledWith(shipment.id, { version: 4, terms: "САМОВЫВОЗ" }));
  });

  it("№ → «файл — не УПД» → новый файл: причина прежнего файла не остаётся", async () => {
    const why = "Нельзя закрыть: приложенный файл — не УПД";
    const left = { ...historical, status: "Отгружена", upd_type: "БУМАГА", upd_number: "", upd_url: "/api/shipping/files/f1" } as Shipment;
    vi.spyOn(shippingApi, "documents").mockResolvedValue({ shipment: { ...left, upd_number: "77", version: 5, not_closed_why: why } as Shipment });
    vi.spyOn(shippingApi, "updScan").mockReturnValue({ scanFile: async () => ({ id: "j", status: "done", result: { scan_file: "f.pdf", recognised: { upd_number: "", upd_date: "", invoice_number: "" } } }) } as never);
    vi.spyOn(shippingApi, "applyUpdScan").mockResolvedValue({ status: "applied", invoice: "", shipment: { ...left, upd_number: "77", version: 7, status: "Закрыта" } as Shipment });
    render(<ShipmentDataWindow shipment={left} close={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("№ УПД"), { target: { value: "77" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText(why)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["%PDF-1.4"], "upd.pdf", { type: "application/pdf" })] } });
    await waitFor(() => expect(screen.queryByText(why)).toBeNull());
  });

  it("самовывоз отправки не шлёт ни скрытого адреса, ни перевозчика", async () => {
    const head = vi.spyOn(shippingApi, "head").mockResolvedValue({ shipment: { ...shipment, terms: "САМОВЫВОЗ", carrier: "", shipping_point: "", version: 5 } });
    render(<ShipmentDataWindow shipment={{ ...shipment, terms: "ДОСТАВКА ТК", carrier: "СДЭК" }} stage="packed" close={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "Пермь" } });
    fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "САМОВЫВОЗ" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(head).toHaveBeenCalledWith(shipment.id, { version: 4, terms: "САМОВЫВОЗ" }));
  });

  it("does not repeat a committed correction when refreshing the list fails", async () => {
    const correction = vi.spyOn(shippingApi, "correctHistory").mockResolvedValue({ shipment: { ...historical, version: 5, phone: "" } });
    render(<ShipmentDataWindow shipment={historical} canCorrectHistory close={vi.fn()} onSaved={vi.fn().mockRejectedValue(new Error("Нет связи"))} />);
    openCorrection();
    fireEvent.click(screen.getByRole("button", { name: "Записать исправление" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Исправление истории сохранено");
    expect(screen.queryByRole("button", { name: "Записать исправление" })).not.toBeInTheDocument();
    expect(correction).toHaveBeenCalledTimes(1);
  });
});

describe("attachUpdFile", () => {
  it.each([["не прочиталось, но файл — УПД: приложен", true], ["не УПД: отказ сервера, а не «файл приложен»", false]])("%s", async (_name, real) => {
    const kept = { ...source, id: "s1", version: 5, upd_url: "/api/shipping/files/f1" } as unknown as Shipment;
    vi.spyOn(shippingApi, "updScan").mockReturnValue({ scanFile: async () => { throw new ApiError("Скан УПД — файл PDF, JPG или PNG", 422); } } as never);
    const refusal = new ApiError("Это не файл УПД: нужен PDF, фото или скан (JPG, PNG) либо файл ЭДО (XML, ZIP)", 422);
    vi.spyOn(shippingApi, "uploadUpd").mockImplementation(async () => { if (!real) throw refusal; return { shipment: kept }; });
    const attached = attachUpdFile({ ...kept, version: 4, upd_url: "", upd_number: "" }, new File(["hello"], "bad.txt"), () => true);
    if (real) expect(await attached).toMatchObject({ shipment: kept, recognised: false });
    else await expect(attached).rejects.toBe(refusal);
  });
  const scanAnswer = { scan_file: "/api/stock/receipts/files/f1", recognised: { supplier: "", inn: "", upd_number: "773", upd_date: "2026-12-10", invoice_number: "", invoice_date: "" } };
  const sent = async (upd_type: string) => {
    const applied: Array<Record<string, unknown>> = [];
    const done = { ...source, id: "s1", version: 4, upd_type, upd_number: "", upd_date: null, upd_url: "" } as unknown as Shipment;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const json = (data: unknown) => new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
      if (url.endsWith("/upd-scan/file")) return json({ result: scanAnswer, status: "done" });
      applied.push(JSON.parse(String(init?.body)));
      return json({ status: "applied", shipment: done, invoice: "" });
    }));
    await attachUpdFile({ ...done, version: 3 } as Shipment, new File(["%PDF"], "upd.pdf", { type: "application/pdf" }), () => true);
    return applied[0];
  };
  it("PDF к отправке «ЭДО» уходит с edo — тип не переписывается на «БУМАГА»", async () => {
    expect((await sent("ЭДО")).edo).toBe(true);
  });
  it("PDF к бумажной отправке edo не несёт", async () => {
    expect((await sent("БУМАГА")).edo).toBeUndefined();
  });
});

describe("пустые ТК, адрес и трек", () => {
  it("readinessItems переносит null в ТК, адресе и треке (после выпуска 92 это ломало вкладку)", () => {
    const nulls = { ...source, carrier: null, shipping_point: null, track_number: null, track_required: true } as unknown as Parameters<typeof readinessItems>[0];
    expect(() => readinessItems(nulls, true)).not.toThrow();
    expect(readinessItems(nulls, true).map((item) => item.label)).toEqual(expect.arrayContaining(["нет адреса", "нет трека"]));
  });
});
