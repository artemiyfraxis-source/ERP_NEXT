import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BenchChain } from "./benchChainReference";
import { RecentMeasures, VnaStandChain } from "./VnaStand";
import { VnaStatusStrip } from "./VnaStatusStrip";
import { buildStandChain } from "./vnaStandModel";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget, type VnaHistoryRow } from "./vnaBenchApi";

afterEach(() => vi.restoreAllMocks());

/* Данные выдуманные: номера, зав. №, ГРН — не настоящие. */
const part = (number: string) => ({ number, name: `Переход ${number}`, text: "3,5 мм вилка – 3,5 мм розетка", article: "ADP1A-35M-35F",
  serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}` });
const session = { id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+01:00", operator: "Оператор",
  steps: [], command: null, items: [], checks: [], ports: {},
  cables: [{ port: 1, cable: part("СИ.100"), adapter: part("СИ.106") }, { port: 2, cable: part("СИ.101"), adapter: part("СИ.107") }] } as unknown as VnaBenchSession;
const state = (extra: Partial<VnaBenchState> = {}) => ({
  device: { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "СИ.900", model: "Planar", warmup_min: 90, refusal: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:00:00+01:00", valid_until: "2026-12-21T14:00:00+01:00", reason: null },
  due: [], session, ...extra }) as unknown as VnaBenchState;

/** Номера звеньев в порядке чтения; закрытые списки «заменить ▾» не считаются. */
const numbers = (root: HTMLElement) => {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll(".vnac-replace-menu").forEach((menu) => menu.remove());
  return (copy.textContent ?? "").match(/(?:СИ|ВО|ИО)\.\d{3}/g) ?? [];
};
const noop = () => undefined;

/** Те же звенья в том же порядке, что рисует прежний `BenchChain`. */
function parity(target: VnaBenchTarget, plan: VnaBenchPlan, title: string, extra: { suggested?: never; fixtures?: never } = {}) {
  const { container: old } = render(<BenchChain session={session} target={target} plan={plan} fixtures={null} suggested={null} locked={false}
    onSide={noop} onPorts={noop} {...extra} />);
  const { container: next } = render(<VnaStandChain chain={buildStandChain({ state: state(), session, target, itemTitle: title, plan, fixtures: null,
    suggested: null, locked: false, onSide: noop, onPorts: noop })} />);
  return [numbers(old), numbers(next)];
}

const adapters = [
  { end: "A", instrument_id: "a1", number: "СИ.008", name: "n", text: "3,5 мм розетка – розетка", characterized: true, article: "ADP1A-35F-35F", serial_number: "A8", grn: "G8" },
  { end: "A", instrument_id: "a2", number: "СИ.012", name: "n", text: "SMA вилка – 3,5 мм розетка", characterized: true },
  { end: "B", instrument_id: "b1", number: "СИ.009", name: "n", text: "розетка – 3,5 мм розетка", characterized: true },
];

it("BenchChain parity: the same links in the same order for a КБ with adapters on both sides", () => {
  const plan = { adapters, adapter_choices: { port1: [], port2: [] } } as unknown as VnaBenchPlan;
  const kb: VnaBenchTarget = { kind: "assembly", task_id: "t", task_number: "ПЗ-1", position: 1, serial: "FRX.1", name: "Кабель", item: "КБ1", operation_id: "o" };
  const [before, after] = parity(kb, plan, "FRX.1 · Кабель");
  expect(before).toEqual(["СИ.100", "СИ.106", "СИ.008", "СИ.012", "СИ.009", "СИ.101", "СИ.107"]);
  expect(after).toEqual(before);
});

it("BenchChain parity: a plain item (СИ) with its own fixtures on the left and the right", () => {
  const target: VnaBenchTarget = { kind: "instrument", instrument_id: "i1", number: "СИ.035", name: "Переход", serial_number: "N1",
    left: [{ instrument_id: "f1", reversed: false }], right: [{ instrument_id: "f2", reversed: false }] };
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "n", text: "t", reversed: false, measured: true });
  const suggested = { ids: new Set(["f1"]), choices: { left: [choice("f1", "СИ.041")], right: [choice("f2", "СИ.042")] } };
  const plan = {} as VnaBenchPlan;
  const { container: old } = render(<BenchChain session={session} target={target} plan={plan} fixtures={null} suggested={suggested} locked={false} onSide={noop} onPorts={noop} />);
  const { container: next } = render(<VnaStandChain chain={buildStandChain({ state: state(), session, target, itemTitle: "СИ.035 · Переход", plan, fixtures: null,
    suggested, locked: false, onSide: noop, onPorts: noop })} />);
  expect(numbers(old)).toEqual(["СИ.100", "СИ.106", "СИ.041", "СИ.035", "СИ.042", "СИ.101", "СИ.107"]);
  expect(numbers(next)).toEqual(numbers(old));
});

it("draws the empty stand with the cables from the card and «Сканируйте изделие или СИ» in the middle", () => {
  const skeleton = state({ session: null, stand: { source: "card", ports: [
    { port: 1, cables: [part("СИ.100")], permanent: [part("СИ.106")] }, { port: 2, cables: [part("СИ.101")], permanent: [] }] } });
  render(<VnaStandChain chain={buildStandChain({ state: skeleton, session: null, target: null, itemTitle: "", plan: null, fixtures: null, suggested: null,
    locked: false, onSide: noop, onPorts: noop })} />);
  const chain = screen.getByRole("group", { name: "Цепочка подключения" });
  expect(within(chain).getByRole("heading", { name: "Сканируйте изделие или СИ" })).toBeInTheDocument();
  expect(chain).toHaveTextContent("зав. № S106");
  expect(chain).toHaveTextContent("ГРН FRX.26.000106");
  expect(chain).toHaveTextContent("ADP1A-35M-35F");
  expect(chain.textContent).not.toMatch(/\bSMA\b/);   // the dark port block: number, article, зав. № and ГРН — no series line (VNA-T1b)
  expect(within(chain).getAllByText("в калибровке")).toHaveLength(2);   // both port blocks say it
  expect(chain.querySelectorAll(".vnac-stand-plane")).toHaveLength(2);
});

it("a stand without any data (old server) draws the plain ports and does not fail", () => {
  render(<VnaStandChain chain={buildStandChain({ state: state({ session: null }), session: null, target: null, itemTitle: "", plan: null, fixtures: null,
    suggested: null, locked: false, onSide: noop, onPorts: noop })} />);
  expect(screen.getByText("Порт 1")).toBeInTheDocument();
  expect(screen.getByText("Порт 2")).toBeInTheDocument();
});

const row = (extra: Partial<VnaHistoryRow>): VnaHistoryRow => ({ id: "r1", measured_at: "2026-12-21T14:12:00+01:00", factory_number: "FRX.1.КБ2.2", serial_number: "x", product: "КБ2",
  item: "i", project: "p", task_number: "ПЗ-1", position: 2, attempt: 1, verdict: "pass", max_vswr: 1.19, max_vswr_mhz: 4820, norm_vswr_max: 1.35, operator: "О", ...extra });

it("«Последние замеры» lists the journal rows with the verdict, and says so when the journal is empty or unreachable", async () => {
  const history = vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [row({}), row({ id: "r2", factory_number: null, serial_number: "FRX.9", verdict: "fail", max_vswr: 1.6 })], truncated: false });
  const { rerender } = render(<RecentMeasures refresh="a" />);
  expect(await screen.findByText("FRX.1.КБ2.2")).toBeInTheDocument();
  expect(screen.getByText("Годен")).toBeInTheDocument();
  expect(screen.getByText("Не годен")).toBeInTheDocument();
  expect(screen.getByText("1,19")).toBeInTheDocument();
  history.mockResolvedValue({ rows: [], truncated: false });
  rerender(<RecentMeasures refresh="b" />);
  expect(await screen.findByText(/Замеров на этом приборе пока нет/)).toBeInTheDocument();
  history.mockRejectedValue(new Error("boom"));
  rerender(<RecentMeasures refresh="c" />);
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("boom"));
  expect(history).toHaveBeenCalledTimes(3);
});

it("the status line is one role=status line with the sentence, the link and the calibration window", () => {
  render(<VnaStatusStrip status={{ tone: "ok", text: "Готов к замеру" }} state={state()} now={Date.parse("2026-12-21T12:00:00+01:00")} />);
  const strip = screen.getByRole("status");
  expect(strip).toHaveAttribute("data-tone", "ok");
  expect(strip).toHaveTextContent("Готов к замеру");
  expect(strip).toHaveTextContent("ВАЦ на связи");
  expect(strip).toHaveTextContent(/Калибровка АКМ .* до 14:00/);
  expect((strip.querySelector(".vnac-strip-bar i") as HTMLElement).style.width).toBe("50%");
});

it("the status line says «не на связи» and «Калибровки нет» honestly", () => {
  const down = state({ session: null, calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null } as never,
    device: { ...state().device, agent_online: false } });
  render(<VnaStatusStrip status={{ tone: "danger", text: "x" }} state={down} />);
  expect(screen.getByRole("status")).toHaveTextContent("ВАЦ не на связи");
  expect(screen.getByRole("status")).toHaveTextContent("Калибровки нет");
});

it("lays a port block out as two compact lines per part: «кабель number article», «зав. № · ГРН»; an empty value is «—», a pair never splits", () => {
  const bare = { number: "СИ.050", name: "n", text: "SMA вилка – N вилка", article: "ADP1A-35F-35M-LONG-ARTICLE" };
  const skeleton = state({ session: null, stand: { source: "card", ports: [{ port: 1, cables: [bare as never], permanent: [] }, { port: 2, cables: [], permanent: [] }] } });
  render(<VnaStandChain chain={buildStandChain({ state: skeleton, session: null, target: null, itemTitle: "", plan: null, fixtures: null, suggested: null,
    locked: false, onSide: noop, onPorts: noop })} />);
  const port = document.querySelector(".vnac-stand-port[data-port=\"1\"]") as HTMLElement;
  const lines = Array.from(port.querySelectorAll(".vnac-stand-part > *")).map((node) => node.textContent);
  expect(lines).toEqual(["кабельСИ.050ADP1A-35F-35M-LONG-ARTICLE", "зав. № —ГРН —"]);   // the article is whole, the ident line is always there (no hover)
  expect(Array.from(port.querySelectorAll(".vnac-stand-pair")).map((node) => node.textContent)).toEqual(["зав. № —", "ГРН —"]);
  expect(port.textContent).not.toContain("SMA вилка – N вилка");   // the port block is no taller than an adapter card
  expect(document.querySelector(".vnac-stand")!.innerHTML).not.toContain("…");
});

it("offers «⇄ поменять порты местами» when both ports can take the other's adapter, and «добавить переход» on an empty port", () => {
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "n", text: "t" });
  const adhoc: VnaBenchTarget = { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG", length_mm: 100, name: "Сборка" };
  const both = { adapters: [{ end: "A", instrument_id: "x", number: "СИ.008", name: "", text: "", characterized: true }, { end: "B", instrument_id: "y", number: "СИ.009", name: "", text: "", characterized: true }],
    adapter_choices: { port1: [choice("x", "СИ.008"), choice("y", "СИ.009")], port2: [choice("x", "СИ.008"), choice("y", "СИ.009")] } } as unknown as VnaBenchPlan;
  const onPorts = vi.fn();
  const chain = buildStandChain({ state: state(), session, target: adhoc, itemTitle: "С", plan: both, fixtures: null, suggested: null, locked: false, onSide: noop, onPorts });
  chain.swap?.();
  expect(onPorts).toHaveBeenCalledWith({ port1: "y", port2: "x" });
  expect(buildStandChain({ state: state(), session, target: adhoc, itemTitle: "С", plan: both, fixtures: null, suggested: null, locked: true, onSide: noop, onPorts }).swap).toBeNull();
  const empty = { adapters: [], adapter_choices: { port1: [choice("x", "СИ.008")], port2: [] } } as unknown as VnaBenchPlan;
  const open = buildStandChain({ state: state(), session, target: adhoc, itemTitle: "С", plan: empty, fixtures: null, suggested: null, locked: false, onSide: noop, onPorts });
  expect(open.direct.left?.summary).toBe("добавить переход");
  open.direct.left?.items[0].pick();
  expect(onPorts).toHaveBeenLastCalledWith({ port1: "x", port2: "" });
  expect(open.direct.right).toBeNull();
});

it("«заменить ▾» is on the links of BOTH ports (the server takes port 1 and port 2); a link with nothing to swap says why", () => {
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "n", text: "t" });
  const kb: VnaBenchTarget = { kind: "assembly", task_id: "t", task_number: "ПЗ-1", position: 1, serial: "FRX.1", name: "К", item: "КБ1", operation_id: "o" };
  const adapter = (end: string, id: string, number: string) => ({ end, instrument_id: id, number, name: "", text: "t", characterized: true });
  const plan = { adapters: [adapter("A", "a1", "СИ.008"), adapter("A", "a2", "СИ.041"), adapter("B", "b1", "СИ.009"), adapter("B", "b2", "СИ.042")],
    adapter_choices: { port1: [choice("a1", "СИ.008"), choice("a3", "СИ.043")], port2: [choice("b1", "СИ.009"), choice("b3", "СИ.046")] } } as unknown as VnaBenchPlan;
  const onPorts = vi.fn();
  const chain = buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan, fixtures: null, suggested: null, locked: false, onSide: noop, onPorts });
  const byNumber = (links: typeof chain.left) => Object.fromEntries(links.map((link) => [link.number, link]));
  const left = byNumber(chain.left), right = byNumber(chain.right);
  // port 1: СИ.008 has СИ.043 to swap with; port 2: СИ.009 has СИ.046 — the same control on both sides
  expect(left["СИ.008"].replace?.items.map((entry) => entry.number)).toEqual(["СИ.008", "СИ.043"]);
  expect(right["СИ.009"].replace?.items.map((entry) => entry.number)).toEqual(["СИ.009", "СИ.046"]);
  right["СИ.009"].replace?.items[1].pick();
  expect(onPorts).toHaveBeenCalledWith({ port1: "a1", port2: "b3" });
  left["СИ.008"].replace?.items[1].pick();
  expect(onPorts).toHaveBeenLastCalledWith({ port1: "a3", port2: "b1" });
  // СИ.041 / СИ.042 are not in the choices lists: nothing to offer — the link says so instead of showing nothing
  expect(left["СИ.041"].replace).not.toBeNull();   // two options exist for the port, the mounted one is simply not marked
  const none = buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan: { ...plan, adapter_choices: { port1: [choice("a1", "СИ.008")], port2: [] } } as VnaBenchPlan,
    fixtures: null, suggested: null, locked: false, onSide: noop, onPorts });
  expect(none.right.every((link) => link.replace === null && link.note === "другого подходящего нет")).toBe(true);
  expect(none.left.every((link) => link.note === "другого подходящего нет")).toBe(true);
  const running = buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan, fixtures: null, suggested: null, locked: true, onSide: noop, onPorts });
  expect(running.right.every((link) => link.replace === null && link.note === undefined)).toBe(true);   // a running measurement locks the controls, no «nothing to swap» claim
  render(<VnaStandChain chain={none} />);
  expect(screen.getAllByText("другого подходящего нет").length).toBe(4);
});

it("one row for up to two links per side; three on a side stack under the ports (port 1 column | item | port 2 column)", () => {
  const kb: VnaBenchTarget = { kind: "assembly", task_id: "t", task_number: "ПЗ-1", position: 1, serial: "FRX.1", name: "К", item: "КБ1", operation_id: "o" };
  const adapter = (end: string, id: string, number: string) => ({ end, instrument_id: id, number, name: "", text: "t", characterized: true });
  const two = { adapters: [adapter("A", "a1", "СИ.008"), adapter("A", "a2", "СИ.041"), adapter("B", "b1", "СИ.009")] } as unknown as VnaBenchPlan;
  const { container, rerender } = render(<VnaStandChain chain={buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan: two, fixtures: null,
    suggested: null, locked: false, onSide: noop, onPorts: noop })} />);
  const chain = () => container.querySelector(".vnac-stand-chain") as HTMLElement;
  expect(chain()).toHaveAttribute("data-layout", "row");
  const three = { adapters: [...two.adapters!, adapter("A", "a3", "СИ.044")] } as unknown as VnaBenchPlan;
  rerender(<VnaStandChain chain={buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan: three, fixtures: null,
    suggested: null, locked: false, onSide: noop, onPorts: noop })} />);
  expect(chain()).toHaveAttribute("data-layout", "stacked");
  // each side's links are under its own port; both ports are drawn, port 2 last in its column (column-reverse puts it on top)
  const side1 = chain().querySelector(".vnac-stand-side-1")!, side2 = chain().querySelector(".vnac-stand-side-2")!;
  expect(numbers(side1 as HTMLElement)).toEqual(["СИ.100", "СИ.106", "СИ.008", "СИ.041", "СИ.044"]);
  expect(numbers(side2 as HTMLElement)).toEqual(["СИ.009", "СИ.101", "СИ.107"]);
  expect(numbers(container)).toEqual(["СИ.100", "СИ.106", "СИ.008", "СИ.041", "СИ.044", "СИ.009", "СИ.101", "СИ.107"]);   // reading order unchanged
});

it("ties a refusal to the stand: the named link carries the cause, «no_adapter» marks the empty side amber, an unknown refusal stays for the button", () => {
  const kb: VnaBenchTarget = { kind: "assembly", task_id: "t", task_number: "ПЗ-1", position: 1, serial: "FRX.1", name: "К", item: "КБ1", operation_id: "o" };
  const adapter = (end: string, id: string, number: string) => ({ end, instrument_id: id, number, name: "", text: "t", characterized: true });
  const build = (plan: VnaBenchPlan) => buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan, fixtures: null, suggested: null, locked: false, onSide: noop, onPorts: noop });
  const named = build({ adapters: [adapter("A", "a1", "СИ.008"), adapter("B", "b1", "СИ.0081")], refusal: { code: "adapter_band", message: "Переход СИ.008 годен только до 4 ГГц" } } as unknown as VnaBenchPlan);
  expect(named.block?.faults).toEqual([{ key: named.left[0].key, number: "СИ.008", cause: "годен только до 4 ГГц", side: "left" }]);
  expect(named.left[0].fault).toBe("годен только до 4 ГГц");
  expect(named.right[0].fault).toBeUndefined();   // «СИ.0081» is another number, not a match
  const empty = build({ adapters: [adapter("A", "a1", "СИ.008")], refusal: { code: "no_adapter", message: "На порту 2 нет перехода" } } as unknown as VnaBenchPlan);
  expect(empty.block).toEqual({ kind: "incomplete", cause: "На порту 2 нет перехода", side: "right" });
  render(<VnaStandChain chain={empty} />);
  expect(document.querySelector(".vnac-stand-missing")).toHaveTextContent("На порту 2 нет перехода");
  expect(document.querySelector("[data-fault]")).toBeNull();
  const other = build({ adapters: [], refusal: { code: "invalid", message: "Нет доступного АКМ" } } as unknown as VnaBenchPlan);
  expect(other.block).toEqual({ kind: "block", cause: "Нет доступного АКМ" });
  expect(build({ adapters: [], refusal: { code: "other_calibration", message: "x" } } as unknown as VnaBenchPlan).block).toBeNull();
});

it("a refusal naming several adapters («; »): every named link is red with its own part; a part naming nothing stays for the button", () => {
  const kb: VnaBenchTarget = { kind: "assembly", task_id: "t", task_number: "ПЗ-1", position: 1, serial: "FRX.1", name: "К", item: "КБ1", operation_id: "o" };
  const adapter = (end: string, id: string, number: string) => ({ end, instrument_id: id, number, name: "", text: "t", characterized: true });
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "n", text: "t" });
  const plan = { adapters: [adapter("A", "a1", "СИ.008"), adapter("B", "b1", "СИ.009")],
    adapter_choices: { port1: [choice("a1", "СИ.008"), choice("a3", "СИ.043")], port2: [choice("b1", "СИ.009"), choice("b3", "СИ.046")] },
    refusal: { code: "adapter_uncharacterized", message: "Переход СИ.008: нет файла замера; Переход СИ.009: файл старше года; АКМ не подтверждён" } } as unknown as VnaBenchPlan;
  const chain = buildStandChain({ state: state(), session, target: kb, itemTitle: "К", plan, fixtures: null, suggested: null, locked: false, onSide: noop, onPorts: noop });
  expect(chain.left[0].fault).toBe("нет файла замера");
  expect(chain.right[0].fault).toBe("файл старше года");
  expect(chain.block?.rest).toBe("АКМ не подтверждён");
  expect(chain.left[0].replace?.items.map((entry) => entry.number)).toEqual(["СИ.008", "СИ.043"]);   // a replacement for each
  expect(chain.right[0].replace?.items.map((entry) => entry.number)).toEqual(["СИ.009", "СИ.046"]);
  render(<VnaStandChain chain={chain} />);
  expect(document.querySelectorAll("[data-fault]")).toHaveLength(2);
});
