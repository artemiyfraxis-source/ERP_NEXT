import { act, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { QcTaskWindow } from "./QcTaskWindow";
import { qualityApi, type QcItemCard, type QcTaskCard } from "./qualityApi";

// Панель ВАЦ — заглушка со своим «замер записан»: в карточке она живёт и под открытым окном изделия.
let measured: () => void = () => undefined;
vi.mock("./QcVnaPanel", () => ({ QcVnaPanel: (props: { onMeasured: () => void }) => { measured = props.onMeasured; return null; } }));
afterEach(() => { vi.restoreAllMocks(); });

const task = { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Сборка SMA", quantity: 1 };
const etk = { item_index: "КБ1", product_name: "", revision: 3, current_revision: 3 };
const item = { serial_id: "s3", position: 3, serial_number: "ПЗ-0412-0003", factory_number: "FRX.831К.КБ1.3", short: ".КБ1.3", state: "waiting", state_name: "Ждёт ОТК", attempt: 1, version: 1, review_version: 1,
  reason: "", defect_number: null, defect_character: "", defect_description: "", decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null };
const vswr = { id: "m1", attempt: 1, max_vswr: 1.27, max_vswr_mhz: 11820, norm_vswr_max: 1.99, verdict: "pass", verdict_name: "Годно", measured_at: "2026-11-27T15:44:00+01:00", inspector: "Контролёр", instrument: "СИ.002" };
const taskCard = { task, etk, control: "", handed_at: null, items_mode: true, norm: null, vswr: { mode: "all", every: null, total: 1, measured: 0, failed: 0, norm_vswr_max: 1.99 },
  items: [{ ...item, in_qc: true, in_sample: true, vswr: null }], without_numbers: 0, measurements: [] } as unknown as QcTaskCard;
const itemCard = (version: number, measurement: typeof vswr | null) => ({ item: { ...item, version, task, etk, handed_at: null, status: "В работе", can_check: true, blocked: "", state_label: "Ждёт ОТК" },
  checks: [{ position: 1, kind: "vswr", title: "КСВН", criterion: "≤ 1,99", source: "", tools: "", required: true, result: null, value: "", instrument_id: null, suggested_instrument_id: null, checked_by: "", checked_at: null }],
  vswr: measurement, measurements: [], attempts: [], instruments: [], defects: [], sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "" }, machine: { vna: true, analyser_id: null, link: "" } }) as unknown as QcItemCard;

// Ревью #1750, п. 2: иначе в окне остались бы «не померено» и старая версия, а запись из него получала бы 409.
it("rereads the open item window when the VNA panel of the card records a measurement: the value and the version are fresh", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(taskCard);
  const read = vi.spyOn(qualityApi, "item").mockResolvedValue(itemCard(1, null));
  const decided = vi.spyOn(qualityApi, "decide").mockResolvedValue({ state: "accepted", state_name: "Годен", defect_number: null, attempt: 1 });
  render(<QcTaskWindow taskId="t1" initialSerial="s3" canQuality canDecide instruments={[]} close={vi.fn()} onChanged={vi.fn()} onOpenBatch={vi.fn()} />);
  const shown = await screen.findByRole("dialog", { name: "ОТК · FRX.831К.КБ1.3" });
  expect(within(shown).getByText("не померено")).toBeInTheDocument();
  read.mockResolvedValue(itemCard(7, vswr));
  await act(async () => { measured(); });
  expect(await within(shown).findByText("1,27")).toBeInTheDocument();
  await act(async () => { within(shown).getByRole("button", { name: "Годно" }).click(); });
  expect(decided).toHaveBeenCalledWith("s3", { version: 7, decision: "accept" });
});
