import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { KitsetAssembly, KitsetCard, KitsetComponent, KitsetExclusion, KitsetKbStage, Principal } from "./api";
import { ProjectsPage } from "./ProjectsPage";

// «КБ снята с заказа» в карточке проекта (владелец 10.12.2026, 663К.3 КБ4): зачёркнутая строка только на чтение,
// «Снять с заказа…» / «Вернуть в заказ…» окном с причиной, отказ сервера и 409 — в окне, отметка в списке проектов.

vi.mock("./HarnessPage", () => ({ HarnessPage: () => <section aria-label="Редактор" /> }));

const editor: Principal = {
  user: { id: "u1", email: "engineer@example.test", name: "Технолог", department: "Производство" },
  roles: ["tech_lead"], access_level: "tech_lead", permissions: { projects: "edit" as const },
};
const viewer: Principal = { ...editor, permissions: { projects: "view" } };
const statuses = ["Новый", "В работе", "ОТК", "Принято складом", "Упаковано", "Отгружено", "Отменён"];
const stage = (index: string): KitsetKbStage => ({ index, status: "Новый", manual: false, tc: false, kit: false, review: null });

const tile = {
  project: "663К.3", customer: "ООО Заказчик", calc_source: "", updated_at: "2026-12-10T10:00:00", updated_by: "Технолог",
  assemblies: 1, lines: 2, kbs: ["КБ1"], excluded_kbs: ["КБ4"], status: "Новый", blocker: "", kb_stages: [stage("КБ1")],
  deadline: null, work_days_left: null, burning: false, next_step: "", next_place: "", ordered: "10", made: "0", shipped: "0",
  blocker_text: "", kit_eta: null, terminal: false,
};
const component: KitsetComponent = { art: "43025-0400", type: "Разъём", name: "Корпус Molex", link: "", per: "2", scrap: "0", batch: "20", unit: "шт", lot: null };
const excluded: KitsetExclusion = { who: "Петрова А.", at: "2026-12-10T14:30:00+01:00", reason: "заказчик убрал позицию" };
const kb = (index: string, patch: Partial<KitsetAssembly> = {}): KitsetAssembly => ({
  index, name: `Жгут ${index}`, run: "10", item: `663К.3${index}`, stage: stage(index), excluded: null,
  techcard: { card_id: `tc-${index}`, status: "Выдана", issued: true, stages: 2, revision: 1 }, kd: [], components: [component], ...patch,
});
const baseCard: KitsetCard = {
  project: "663К.3", customer: "ООО Заказчик", calc_source: "", updated_at: "2026-12-10T10:00:00", updated_by: "Технолог",
  version: 7, status: "Новый", blocker: "", stages: statuses.slice(0, 6), review_values: ["не проверена", "проверена", "с погрешностями"],
  assemblies: [kb("КБ1"), kb("КБ2", { techcard: null }), kb("КБ4", { stage: null, excluded })],
};
const now = {
  project: "663К.3", customer: "ООО Заказчик", deadline: null, work_days_left: null, burning: false, next_step: "", next_place: "",
  ordered: "10", made: "0", shipped: "0", blocker_text: "", kit_eta: null, terminal: false,
  rights: { work: false, quality: false, shipping: false, kitting: false }, kbs: [],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

type Handler = (url: string, method: string, body: unknown) => Response | undefined;
let card: KitsetCard;
let calls: Array<{ url: string; body: unknown }>;
let handler: Handler;

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  window.history.replaceState({}, "", "/?section=projects");
  card = structuredClone(baseCard);
  calls = [];
  handler = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = decodeURIComponent(String(input));
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    if (method === "POST") calls.push({ url, body });
    const own = handler(url, method, body);
    if (own) return own;
    if (url.startsWith("/api/techcards/kitsets?sort=")) return json({ items: [tile], statuses });
    if (url === "/api/techcards/kitsets/663К.3" && method === "GET") return json(card);
    if (url === "/api/techcards/kitsets/663К.3/now") return json(now);
    if (url === "/api/techcards/kitsets/663К.3/issue" && method === "GET") {
      return json({ project: "663К.3", assemblies: [{ index: "КБ1", name: "Жгут КБ1", run: "10", has_items: true, request: null }] });
    }
    return json({});
  }));
});

async function openCard(tab = "Где сейчас", principal = editor) {
  render(<ProjectsPage principal={principal} />);
  fireEvent.click(await screen.findByText("663К.3"));
  fireEvent.click(await screen.findByRole("tab", { name: tab }));
}

const row = (index: string) => within(screen.getByRole("table", { name: "Где сейчас по КБ" })).getByText(index).closest("tr")!;
/** «⋯» строки КБ: открыть и вернуть пункт. */
const action = (index: string, name: string) => {
  fireEvent.click(within(row(index)).getByRole("button", { name: `Действия с ${index}` }));
  return within(screen.getByRole("menu", { name: `Действия с ${index}` })).getByRole("menuitem", { name });
};
const cardReads = () => (fetch as unknown as { mock: { calls: Array<[RequestInfo | URL, RequestInit?]> } }).mock.calls
  .filter(([input, init]) => decodeURIComponent(String(input)) === "/api/techcards/kitsets/663К.3" && !init?.method).length;

describe("КБ снята с заказа — карточка проекта", () => {
  it("список: снятая КБ — коротко рядом с номером проекта, без своей колонки", async () => {
    render(<ProjectsPage principal={editor} />);
    const table = await screen.findByRole("table");
    const mark = within(table).getByText("снята КБ4");
    expect(mark.getAttribute("title")).toBe("Сняты с заказа: КБ4");
    expect(within(table).queryByRole("columnheader", { name: /Снят/ })).toBeNull();
  });

  it("«Где сейчас»: снятая КБ зачёркнута, со словами «снята с заказа» и кто / когда / почему; строка только на чтение", async () => {
    await openCard();
    const off = row("КБ4");
    expect(off).toHaveClass("kb-off");
    expect(within(off).getByText("КБ4")).toHaveClass("kb-off-name");
    const mark = within(off).getByText("снята с заказа");
    expect(mark.getAttribute("title")).toMatch(/^КБ4 снята с заказа: Петрова А\., 10\.12(?:\.2026)? \d\d:30 — заказчик убрал позицию$/);
    expect(mark).toHaveAttribute("tabindex", "0");
    // Живая КБ правится; снятая — нет: ни тиража, ни этапа, ни количеств, ни «＋ файл», ни перехода в ТК.
    expect(screen.getByRole("button", { name: /Изменить тираж КБ1/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Изменить тираж КБ4/ })).toBeNull();
    expect(screen.getByLabelText("Этап КБ1")).toBeTruthy();
    expect(screen.queryByLabelText("Этап КБ4")).toBeNull();
    expect(screen.queryByLabelText("Проверка ТК КБ4")).toBeNull();
    expect(within(off).queryByRole("button", { name: "Количества КБ4" })).toBeNull();
    expect(within(off).queryByRole("button", { name: /КД КБ4/ })).toBeNull();
    expect(within(off).queryByRole("button", { name: /^ТК КБ4/ })).toBeNull();
    // Вкладки ТК у снятой КБ нет: работы по ней не будет.
    expect(screen.getByRole("tab", { name: "ТК" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: /КБ4/ })).toBeNull(); // снятой КБ нет и в выборе КБ на вкладке «ТК»
    // Действие — в «⋯» строки: у живой «Снять с заказа…», у снятой только «Вернуть в заказ…».
    expect(action("КБ1", "Снять с заказа…")).toHaveClass("kb-menu-danger");
    action("КБ4", "Вернуть в заказ…");
    expect(within(screen.getByRole("menu", { name: "Действия с КБ4" })).getAllByRole("menuitem")).toHaveLength(1);
  });

  it("последняя живая КБ не снимается: серый пункт открывает окно «отмените проект»", async () => {
    card = { ...baseCard, assemblies: [kb("КБ1"), kb("КБ4", { stage: null, excluded })] };
    await openCard("Где сейчас");
    fireEvent.click(action("КБ1", "Снять с заказа…"));
    expect(screen.getByRole("dialog", { name: "Эту КБ снять нельзя" })).toHaveTextContent(/последняя КБ — отмените проект/);
    expect(action("КБ4", "Вернуть в заказ…")).toBeEnabled();
  });

  it("без права правки — ни «Снять с заказа», ни «Вернуть в заказ», зачёркнутая КБ видна", async () => {
    await openCard("Где сейчас", viewer);
    expect(row("КБ4")).toHaveClass("kb-off");
    fireEvent.click(within(row("КБ1")).getByRole("button", { name: "Действия с КБ1" }));
    expect(screen.queryByRole("menuitem", { name: /с заказа|в заказ|Количества|тираж|Проверка/ })).toBeNull();
    expect(within(row("КБ4")).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Заказ" })).toBeNull();
  });

  it("«Спецификация»: снятая КБ отмечена в списке; открыта — кто / когда / почему, строки и ГРН не правятся", async () => {
    await openCard("Спецификация");
    const live = screen.getAllByLabelText("Спецификация КБ1")[0];
    expect(within(live).getByLabelText("На 1 шт 43025-0400")).toBeEnabled();
    expect(within(live).getByRole("button", { name: "выбрать со склада" })).toBeEnabled();
    const item = within(screen.getByRole("navigation", { name: "КБ проекта" })).getByRole("button", { name: /^КБ4,/ });
    expect(item).toHaveTextContent("снята");
    expect(item.getAttribute("title")).toMatch(/снята с заказа: Петрова А\., 10\.12(?:\.2026)? \d\d:30 — заказчик убрал позицию$/);
    expect(screen.getByText("Снята с заказа: КБ4")).toBeTruthy();  // планшет и телефон: список КБ — закрытое поле выбора
    fireEvent.click(item);
    expect(screen.getByText(/^Снята с заказа: Петрова А\., 10\.12(?:\.2026)? \d\d:30 — заказчик убрал позицию\./)).toBeTruthy();
    expect(screen.getByText(/На комплектацию не отправляется, строки только для просмотра\./)).toBeTruthy();
    const off = screen.getAllByLabelText("Спецификация КБ4")[0];
    expect(within(off).getByLabelText("На 1 шт 43025-0400")).toBeDisabled();
    expect(within(off).getByRole("button", { name: "выбрать со склада" })).toBeDisabled();
  });

  it("«Снять с заказа…»: без причины кнопка выключена; отказ 422 — в окне как есть, окно остаётся; успех — окно закрыто, карточка перечитана", async () => {
    let refuse = true;
    handler = (url, method) => {
      if (url !== "/api/techcards/kitsets/663К.3/kb/КБ1/exclude" || method !== "POST") return undefined;
      if (refuse) {
        return json({ detail: "Нельзя снять КБ1 с заказа: заявка на комплектацию REQ.26.0000001 (Новая) — сначала отмените её." }, 422);
      }
      card = { ...card, version: 8, assemblies: card.assemblies.map((item) => item.index === "КБ1" ? { ...item, stage: null, excluded } : item) };
      return json({ project: "663К.3", index: "КБ1", version: 8, excluded, journal: [], goods: null, reserve_error: "ГРН FRX.1 занят" });
    };
    await openCard();
    fireEvent.click(action("КБ1", "Снять с заказа…"));
    const dialog = await screen.findByRole("dialog", { name: "Снять с заказа КБ1" });
    expect(dialog).toHaveTextContent("КБ1 «Жгут КБ1», 10 шт. КБ не будет");
    expect(dialog).toHaveTextContent("КБ не будет отправляться на комплектацию, планироваться и запускаться; её можно вернуть");
    const submit = within(dialog).getByRole("button", { name: "Снять с заказа" });
    expect(submit).toBeDisabled();
    expect(within(dialog).getByText("укажите причину")).toBeTruthy();
    expect(within(dialog).getByLabelText("Причина")).toHaveAttribute("data-autofocus");  // курсор сразу в причине (PRJ-16)
    fireEvent.change(within(dialog).getByLabelText("Причина"), { target: { value: "  заказчик убрал позицию " } });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Нельзя снять КБ1 с заказа: заявка на комплектацию REQ.26.0000001 (Новая) — сначала отмените её.");
    expect(calls.at(-1)).toEqual({ url: "/api/techcards/kitsets/663К.3/kb/КБ1/exclude", body: { reason: "заказчик убрал позицию", version: 7 } });
    expect(screen.getByRole("dialog", { name: "Снять с заказа КБ1" })).toBeTruthy();
    const readsBefore = cardReads();
    refuse = false;
    fireEvent.click(within(dialog).getByRole("button", { name: "Снять с заказа" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Снять с заказа КБ1" })).toBeNull());
    expect(await screen.findByText("КБ1 снята с заказа.")).toBeTruthy();
    expect(screen.getByText("Резерв ГРН пересчитан не полностью: ГРН FRX.1 занят")).toBeTruthy();
    await waitFor(() => expect(cardReads()).toBeGreaterThan(readsBefore));
    await waitFor(() => expect(row("КБ1")).toHaveClass("kb-off"));
  });

  it("«Вернуть в заказ…»: окно с кто / когда / почему; 409 — «обновите» с кнопкой обновления; затем возврат с новой версией", async () => {
    let stale = true;
    handler = (url, method) => {
      if (url !== "/api/techcards/kitsets/663К.3/kb/КБ4/restore" || method !== "POST") return undefined;
      if (stale) return json({ detail: "Карточка проекта изменена — обновите и повторите." }, 409);
      card = { ...card, version: 9, assemblies: card.assemblies.map((item) => item.index === "КБ4" ? { ...item, stage: stage("КБ4"), excluded: null } : item) };
      return json({ project: "663К.3", index: "КБ4", version: 9, excluded: null, journal: [], goods: null, reserve_error: "" });
    };
    await openCard();
    fireEvent.click(action("КБ4", "Вернуть в заказ…"));
    const dialog = await screen.findByRole("dialog", { name: "Вернуть в заказ КБ4" });
    expect(dialog).toHaveTextContent(/КБ4 «Жгут КБ4», 10 шт — снята с заказа: Петрова А\., 10\.12(?:\.2026)? \d\d:30 — заказчик убрал позицию\./);
    fireEvent.click(within(dialog).getByRole("button", { name: "Вернуть в заказ" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Карточка проекта изменена — обновите и повторите.");
    expect(calls.at(-1)?.body).toEqual({ version: 7 });
    // Пока окно открыто, карточку успели поменять: «Обновить карточку» перечитывает её, следующий запрос — с новой версией.
    card = { ...card, version: 8 };
    fireEvent.click(within(dialog).getByRole("button", { name: "Обновить карточку" }));
    await waitFor(() => expect(within(dialog).queryByRole("alert")).toBeNull());
    stale = false;
    fireEvent.click(within(dialog).getByRole("button", { name: "Вернуть в заказ" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Вернуть в заказ КБ4" })).toBeNull());
    expect(calls.at(-1)).toEqual({ url: "/api/techcards/kitsets/663К.3/kb/КБ4/restore", body: { version: 8 } });
    expect(await screen.findByText("КБ4 возвращена в заказ.")).toBeTruthy();
    await waitFor(() => expect(row("КБ4")).not.toHaveClass("kb-off"));
  });
});
