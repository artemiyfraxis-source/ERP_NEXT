import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { genSnapshot } from "./genBuildState";
import { initState, makeGen, type GenData } from "./tcGenLogic";
import { toCheck } from "./test/pressBuild";

/*
 * «Почему КСВН не проверяется» записано в сборке выданной карты (`vswrControl.reason`) и возвращается с формой. Править его негде, поэтому оно видно у
 * режима, уходит вместе с «Не проверять» и не переезжает в другую карту с её настройками.
 */
const REASON = "Контроль КСВН снят: нет переходника к прибору";
const NAME = "Сборка RG316 150mm";
const parts = [
  { id: "k", type: "Кабель", name: "RG316", art: "RG316", kd: "", qty: 0.2 },
  { id: "a", type: "Соед", name: "SMA", art: "SMA-J", kd: "", qty: 1 },
  { id: "b", type: "Соед", name: "SMA", art: "SMA-K", kd: "", qty: 1 },
];
const TEMPLATES = ["CUT_COAX+2strip", "CTRL_VSWR_coax"].map((code) => ({ id: code, title: `${code} | ${code}`, category: "Контроль" }));
const D: GenData = { components: parts, assemblyInfo: { "Индекс": "КБ1", "Наименование": NAME, "Кол-во": "10" }, projectNo: "P-1", templates: TEMPLATES,
  ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] };
/** Выданная карта «Не проверять»: причина — в сборке, снимок формы её не знает. */
function issued(): ProjectTechcard {
  const S0 = initState(D), S = { ...S0, coax: { ...S0.coax, vswrMode: "none" as const } }, cfg = makeGen(D, S).buildConfig() as { coax: Record<string, unknown> };
  return { id: "40000000-0000-0000-0000-000000000041", version: 3, project: "P-1", item_index: "КБ1", product_name: NAME, source_calculation: "", deadline: null, status: "Выдана", revision: 2,
    manual_operation_keys: [], document: { operations: [], build_config: JSON.parse(JSON.stringify({ ...cfg, coax: { ...cfg.coax, vswrControl: { mode: "none", every: null, reason: REASON } }, gen_state: genSnapshot(parts, S, {}, {}) })) },
    created_at: "2026-12-20T10:00:00+01:00", updated_at: "2026-12-20T10:00:00+01:00", issued_at: "2026-12-20T10:00:00+01:00" } as unknown as ProjectTechcard;
}
const kit = (project: string): KitsetBom => ({ project, index: "КБ1", name: NAME, run: "10", part_qty: "10", calc_source: "", calc_ops: [], components: parts });

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });
function mockApi(cards: ProjectTechcard[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input).split("?")[0], source = cards.find((card) => path === `/api/techcards/projects/${card.id}`);
    const body = path === "/api/techcards/templates" ? { metadata: null, items: TEMPLATES.map((t) => ({ ...t, code: t.id, name: "", steps: 1, tooling: 1 })) }
      : source ?? (path === "/api/techcards/projects" ? { items: cards.map((card) => ({ ...card, document: null })) } : { metadata: null, columns: [], records: [], items: [], cards: [], draft: null });
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}
const mode = async () => screen.findByRole("radiogroup", { name: "Контроль КСВН" });
const pick = async (name: string) => { fireEvent.click(within(await mode()).getByRole("radio", { name })); };
/** Что уходит в сборку. */
async function built(onBuild: ReturnType<typeof vi.fn>, button: RegExp) {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
  toCheck();
  fireEvent.click(await screen.findByRole("button", { name: button }));
  const confirm = screen.queryByRole("button", { name: /^Выпустить с \d+ предупреждени/ });
  if (confirm) { fireEvent.change(screen.getByPlaceholderText("Почему так можно"), { target: { value: "Так решено" } }); fireEvent.click(screen.getByRole("button", { name: /^Выпустить с \d+ предупреждени/ })); }
  await waitFor(() => expect(onBuild).toHaveBeenCalled());
  return (onBuild.mock.calls[0][0] as { coax: Record<string, unknown> }).coax.vswrControl;
}

it("the reason of the card is shown next to «Не проверять» and goes back with the card", async () => {
  mockApi();
  const onBuild = vi.fn().mockResolvedValue(true);
  render(<TcGenerator card={issued()} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit("P-1")} />);
  expect(await screen.findByText(`причина: ${REASON}`)).toBeInTheDocument();
  expect(within(await mode()).getByRole("radio", { name: "Не проверять" })).toBeChecked();
  expect(await built(onBuild, /^Выпустить ревизию 3$/)).toEqual({ mode: "none", every: null, reason: REASON });
});

it.each([["another mode", async () => pick("Каждое изделие")], ["the passport of every item", async () => { fireEvent.click(await screen.findByRole("switch", { name: /Паспорт по ВАЦ/ })); }]])(
  "%s drops the reason for good: «Не проверять» afterwards has none", async (_name, leave) => {
    mockApi();
    const onBuild = vi.fn().mockResolvedValue(true);
    render(<TcGenerator card={issued()} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit("P-1")} />);
    await screen.findByText(`причина: ${REASON}`);
    await leave();
    expect(screen.queryByText(/^причина:/)).not.toBeInTheDocument();
    const passport = screen.getByRole("switch", { name: /Паспорт по ВАЦ/ });
    if ((passport as HTMLInputElement).checked) fireEvent.click(passport);
    await pick("Не проверять");
    expect(screen.queryByText(/^причина:/)).not.toBeInTheDocument();
    expect(await built(onBuild, /^Выпустить ревизию 3$/)).toEqual({ mode: "none", every: null });
  });

it("a draft keeps the coax block as it was left; «Отбросить» returns the card's own — the added norm goes, the reason is back", async () => {
  mockApi();
  const open = () => render(<TcGenerator card={issued()} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit("P-1")} userId="u1" />);
  const NORM = "Норма заказчика: КСВН не более", first = open();
  await screen.findByText(`причина: ${REASON}`);
  await pick("Каждое изделие");
  fireEvent.change(screen.getByLabelText(NORM), { target: { value: "1,3" } });
  first.unmount();

  open();
  expect(await screen.findByLabelText(NORM)).toHaveValue("1,3");
  expect(screen.queryByText(/^причина:/)).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Отбросить" }));
  expect(await screen.findByText(`причина: ${REASON}`)).toBeInTheDocument();
  await pick("Каждое изделие");
  expect(screen.getByLabelText(NORM)).toHaveValue("");
});

it("«Взять настройки» takes the mode, not the reason: that was decided for the other card", async () => {
  const empty = { ...issued(), id: "40000000-0000-0000-0000-000000000042", project: "P-2", status: "Черновик", revision: 0, document: null, issued_at: null } as ProjectTechcard;
  mockApi([issued(), empty]);
  const onBuild = vi.fn().mockResolvedValue(true);
  render(<TcGenerator card={empty} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit("P-2")} />);
  fireEvent.click(await screen.findByRole("button", { name: "Взять настройки из P-1 КБ1" }));
  await waitFor(async () => expect(within(await mode()).getByRole("radio", { name: "Не проверять" })).toBeChecked());
  expect(screen.queryByText(/^причина:/)).not.toBeInTheDocument();
  expect(await built(onBuild, /^Сохранить черновик ЭТК$/)).toEqual({ mode: "none", every: null });
});
