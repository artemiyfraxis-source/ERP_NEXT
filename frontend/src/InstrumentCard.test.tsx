import { afterEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { InstrumentCard } from "./InstrumentCard";
import type { ProductionInstrument } from "./api";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
afterEach(() => vi.restoreAllMocks());

const record = (patch: Partial<ProductionInstrument> = {}) => ({
  id: "i1", version: 1, inventory_number: "СИ.900", name: "Мультиметр", instrument_type: "тип", kind: "Средство измерений", category: "СИ",
  parent_id: null, serial_number: "1", manufacturer: "М", doc_designation: "", quantity: 1, storage_location: "", warehouse_grn: "",
  verification_number: "С-1", verified_at: "2026-12-20", verification_due: "2026-12-25", status: "Действует", files: [], ...patch,
}) as ProductionInstrument;

function show(item: ProductionInstrument) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({}));
  render(<InstrumentCard record={item} onRecord={vi.fn()} source="references" canEditIdentity={false} canEdit={false}
    referenceFields={false} customColumns={[]} revision={0} close={vi.fn()} onChanged={vi.fn()} onAccessory={vi.fn()} onEdit={vi.fn()} />);
}

it("shows the verification date and the same display status as the list", () => {
  show(record({ display_status: "До 30 дней" }));
  expect(screen.getByText("Дата поверки")).toBeInTheDocument();
  expect(screen.getByText("20.12.2026")).toBeInTheDocument();
  expect(screen.getByText("До 30 дней")).toBeInTheDocument();
});

it("falls back to the stored status when an older answer has no display status or date", () => {
  show(record({ display_status: undefined, verified_at: null }));
  expect(screen.getByText("Действует")).toBeInTheDocument();
  expect(screen.queryByText("Дата поверки")).toBeNull();
});

/** Карточка в «Оборудовании»: ответы сервера по концу адреса, остальным — пусто. */
function showProduction(item: ProductionInstrument, answers: Record<string, () => unknown> = {}) {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => json(Object.entries(answers).find(([path]) => String(url).endsWith(path))?.[1]() ?? {}));
  render(<InstrumentCard record={item} onRecord={vi.fn()} source="production" canEditIdentity canEdit={false} referenceFields={false} customColumns={[]} revision={0}
    close={vi.fn()} onChanged={vi.fn()} onAccessory={vi.fn()} onEdit={vi.fn()} />);
  return (path: string) => fetch.mock.calls.filter(([url]) => String(url).endsWith(path)).length;
}

it("a VNA shows its control adapter above the journal; an approved curve reads the journal again", async () => {
  const values = { vswr_dev: 0.001, vswr_limit: 0.0156, s21_dev_db: 0.01, s21_limit_db: 0.1 };
  const adapter = { appointment: "a1", version: 1, id: "i4", number: "ВО.004", name: "Переход", serial_number: "N1", appointed_at: "2026-12-16T09:00:00Z", appointed_by: "Орлов", reason: "лучший из двух", problems: [] };
  const view = { instrument_id: "i1", applicable: true, limits_note: "", adapter, curve: null, appoint: null, approve: { allowed: true, refusal: "" }, history: [],
    waiting: { series: "r1", measured_at: "2026-12-23T11:00:00Z", measured_by: "Петрова", second: values, third: values, change: null, problem: "" } };
  const asked = showProduction(record({ vna_app: "S2VNA" }), { "/control-adapter": () => view, "/reference-curve": () => ({ ...view, waiting: null, approve: null }),
    "/vna-checks": () => ({ instrument_id: "i1", applicable: true, due: [], records: [] }) });
  fireEvent.click(await screen.findByRole("button", { name: "Утвердить кривую…" }));
  expect(await screen.findByText("Проверок ещё нет: калибровку и проверки проводят на рабочем месте ВАЦ.")).toBeInTheDocument();
  const [control, journal] = [screen.getByRole("region", { name: "Контрольный переход" }), screen.getByRole("region", { name: "Журнал проверок ВАЦ" })];
  expect(control.compareDocumentPosition(journal) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const before = asked("/vna-checks");
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "первая кривая перехода" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Утвердить" })); });
  await waitFor(() => expect(asked("/vna-checks")).toBe(before + 1));
  expect(asked("/control-adapter")).toBe(1);
});

it("other instruments are not asked for a control adapter", async () => {
  for (const vna_app of [null, "ArinstVL"]) {
    const asked = showProduction(record({ vna_app } as Partial<ProductionInstrument>));
    await waitFor(() => expect(asked("/vna-checks")).toBe(1));
    expect(asked("/control-adapter")).toBe(0);
    vi.restoreAllMocks();
  }
});

it("a reference curve of the VNA taken with an adapter is its document, not a measurement judged by the adapter's norm", async () => {
  const file = (id: string, file_name: string) => ({ id, kind: "Прочее" as const, file_name, size: 1, uploaded_at: "2026-12-23T12:00:00+01:00", uploaded_by_name: "ОТК", deletable: false });
  showProduction(record({ inventory_number: "ВО.004", category: "ВО", files: [file("m", "Замер ВАЦ S50180, 02.12.2026, ВО.004.s2p"), file("c", "Эталонная кривая ВАЦ S50180, 23.12.2026, ВО.004.s2p")] }));
  const measured = await screen.findByRole("table", { name: "Замеры на ВАЦ" });
  expect(within(measured).getAllByRole("row")).toHaveLength(2);
  expect(within(measured).getByRole("link", { name: /Замер ВАЦ/ })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Эталонная кривая ВАЦ S50180, 23.12.2026, ВО.004.s2p" }).closest("li")).toHaveTextContent(/^Прочее/);
  expect(screen.queryByRole("button", { name: "Сделать эталоном другой замер" })).toBeNull();
});
