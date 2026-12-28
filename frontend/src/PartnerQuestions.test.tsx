import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { PartnerQuestions, changeText, difference } from "./PartnerQuestions";
import type { PartnerQuestion } from "./partnerQuestionsApi";

const row = (art: string, before: string, after: string, change: "added" | "removed" | "changed", tolling = false) =>
  ({ art, name: art, unit: "шт", before, after, change, tolling: { before: false, after: tolling } });
const question = (patch: Partial<PartnerQuestion> = {}): PartnerQuestion => ({
  id: "q1", kind: "changed", index: "КБ5", why: "ЭТК выдана", asked_at: "2026-12-28T12:00:00+01:00", partner_number: "777К.2", partner_index: "КБ6",
  name: { before: "Сборка АБВГ.001.02.00000.206.00", after: "Сборка АБВГ.001.02.00000.205.00" }, run: { before: "60", after: "60", note: "" },
  rows: [row("XT60H-M", "1", "0", "removed"), row("SMR-02V-B", "0", "1", "added"), row("ТУТ 8/4", "0.1", "0.2", "changed")], same: 2, ...patch,
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let answers: Record<string, () => Promise<Response> | Response>;
let posts: Array<{ url: string; body: unknown }>;
let list: PartnerQuestion[];

beforeEach(() => {
  vi.restoreAllMocks();
  posts = []; list = [question()];
  answers = { get: () => json({ project: "777К.2", version: 8, questions: list }) };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") {
      posts.push({ url, body: JSON.parse(String(init.body)) });
      return answers.post ? answers.post() : json({ project: "777К.2", version: 9, index: "КБ5", accepted: true, errors: [] });
    }
    return answers.get!();
  }));
});

function show(props: Partial<Parameters<typeof PartnerQuestions>[0]> = {}) {
  const calls = { reload: vi.fn(async () => {}), setNote: vi.fn(), setWarning: vi.fn() };
  const view = render(<PartnerQuestions project="777К.2" version={8} canEdit refreshKey={0} {...calls} {...props} />);
  return { ...calls, ...view };
}
const openWindow = async () => { fireEvent.click(await screen.findByRole("button", { name: "Сравнить и решить: КБ5" })); return screen.getByRole("dialog"); };

it("says in one line what the partner did", () => {
  expect(changeText(question())).toBe("другое название, убрано: 1 строка, добавлено: 1 строка, изменено: 1 строка (количество)");
  expect(changeText(question({ name: { before: "А", after: "А" }, rows: [{ ...row("X", "1", "1", "changed"), scrap: { before: "0", after: "3" } }] }))).toBe("изменено: 1 строка (% брака)");
  expect(changeText(question({ name: { before: "А", after: "А" }, rows: [], run: { before: "60", after: "0", note: "" } }))).toBe("тираж 60 → 0");
  expect(changeText(question({ kind: "dropped", partner_index: null }))).toBe("партнёр убрал эту КБ из своего списка");
  expect(changeText(question({ kind: "new", index: "КБ19", partner_index: "КБ5" }))).toBe("КБ5 партнёра «Сборка АБВГ.001.02.00000.205.00» — у нас встанет как КБ19");
  expect(changeText(question({ name: { before: "А", after: "А" }, rows: [] }))).toBe("вариант партнёра уже совпадает с нашим");
});

it("marks the whole number or word two names differ in", () => {
  expect(difference("АБ.206.00", "АБ.205.00")).toEqual({ start: "АБ.", left: "206", right: "205", end: ".00" });
  expect(difference("Кабель", "Жгут")).toEqual({ start: "", left: "Кабель", right: "Жгут", end: "" });
  expect(difference("Сборка 20", "Сборка 200")).toEqual({ start: "Сборка ", left: "20", right: "200", end: "" });
});

it("shows both variants and keeps ours with one press, over the card version it has read", async () => {
  const calls = show();
  const window_ = await openWindow();
  expect(within(window_).getByText("206", { selector: "mark" })).toBeInTheDocument();
  expect(within(window_).getByText("205", { selector: "mark" })).toBeInTheDocument();
  expect(within(window_).getByText("У партнёра (КБ6)")).toBeInTheDocument();
  expect(within(window_).getAllByRole("row").slice(1).map((item) => item.textContent)).toEqual(["XT60H-Mшт1убрана", "SMR-02V-Bшт—1", "ТУТ 8/4шт0,10,2"]);
  answers.get = () => json({ project: "777К.2", version: 8, questions: [] });
  fireEvent.click(within(window_).getByRole("button", { name: "Оставить наш вариант" }));
  await waitFor(() => expect(calls.setNote).toHaveBeenCalledWith("КБ5: оставлен наш вариант."));
  expect(posts).toEqual([{ url: "/api/techcards/kitsets/777К.2/partner-questions/q1", body: { accept: false, version: 8 } }]);
  await waitFor(() => expect(screen.queryByText(/Партнёр изменил КБ/)).toBeNull());
  expect(calls.reload).toHaveBeenCalledTimes(1);
});

it("accepts only after a confirmation that says what stays as it is, and tells what did not follow", async () => {
  answers.post = () => json({ project: "777К.2", version: 9, index: "КБ5", accepted: true, errors: ["резервы: партия занята"] });
  const calls = show();
  const window_ = await openWindow();
  fireEvent.click(within(window_).getByRole("button", { name: "Принять вариант партнёра…" }));
  expect(posts).toEqual([]);
  expect(within(window_).getByRole("alert")).toHaveTextContent("Название, состав и тираж КБ5 станут как у партнёра. ЭТК, КД и заявки на комплектацию останутся прежними.");
  fireEvent.click(within(window_).getByRole("button", { name: "Принять вариант партнёра" }));
  await waitFor(() => expect(calls.setWarning).toHaveBeenCalledWith("КБ5: решение записано, но не всё пошло следом — резервы: партия занята."));
  expect(posts[0]!.body).toEqual({ accept: true, version: 8 });
});

it("keeps the window on a refusal and offers to read the card again when it has changed", async () => {
  answers.post = () => json({ detail: "Этот вопрос уже закрыт: его решил другой человек или партнёр прислал новое. Обновите карточку." }, 409);
  const calls = show();
  const window_ = await openWindow();
  fireEvent.click(within(window_).getByRole("button", { name: "Оставить наш вариант" }));
  expect(await within(window_).findByText(/уже закрыт/)).toBeInTheDocument();
  expect(calls.setNote).not.toHaveBeenCalled();
  fireEvent.click(within(window_).getByRole("button", { name: "Обновить карточку" }));
  await waitFor(() => expect(calls.reload).toHaveBeenCalled());
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("a reader compares and does not decide", async () => {
  show({ canEdit: false });
  fireEvent.click(await screen.findByRole("button", { name: "Сравнить: КБ5" }));
  const window_ = screen.getByRole("dialog");
  expect(within(window_).queryByRole("button", { name: /Оставить|Принять/ })).toBeNull();
  expect(within(window_).getByText(/Решает технолог или менеджер проекта/)).toBeInTheDocument();
});

it("shows nothing without questions, on an old server and for an unknown answer; a failure is said and repeated", async () => {
  for (const answer of [() => json({ project: "777К.2", version: 8, questions: [] }), () => json({ detail: "Not Found" }, 404), () => json({})]) {
    answers.get = answer;
    const { container, unmount } = show();
    await act(async () => { await Promise.resolve(); });
    expect(container).toBeEmptyDOMElement();
    unmount();
  }
  answers.get = () => json({ detail: "x" }, 500);
  show();
  const again = await screen.findByRole("button", { name: "Повторить" });
  answers.get = () => json({ project: "777К.2", version: 8, questions: list });
  fireEvent.click(again);
  expect(await screen.findByText(/нужно решение: 1/)).toBeInTheDocument();
});

it("a late answer for the project left behind opens nothing, and the last of two readings wins", async () => {
  const waiting: Array<(value: Response) => void> = [];
  answers.get = () => new Promise<Response>((resolve) => { waiting.push(resolve); });
  const calls = { reload: vi.fn(async () => {}), setNote: vi.fn(), setWarning: vi.fn() };
  const view = render(<PartnerQuestions project="777К.2" version={8} canEdit refreshKey={0} {...calls} />);
  view.rerender(<PartnerQuestions project="778К.1" version={3} canEdit refreshKey={0} {...calls} />);
  view.rerender(<PartnerQuestions project="778К.1" version={3} canEdit refreshKey={1} {...calls} />);
  await waitFor(() => expect(waiting).toHaveLength(3));
  await act(async () => { waiting[2]!(json({ project: "778К.1", version: 3, questions: [question({ index: "КБ1" })] })); });
  expect(await screen.findByRole("button", { name: "Сравнить и решить: КБ1" })).toBeInTheDocument();
  await act(async () => {
    waiting[0]!(json({ project: "777К.2", version: 8, questions: list }));
    waiting[1]!(json({ project: "778К.1", version: 3, questions: [] }));
  });
  expect(screen.getByRole("button", { name: "Сравнить и решить: КБ1" })).toBeInTheDocument();
});

it("names a new and a dropped КБ for what they are", async () => {
  list = [question({ id: "n", kind: "new", index: "КБ19", partner_index: "КБ5", why: "под этим индексом у нас другая КБ", name: { before: null, after: "Сборка 205" }, run: { before: null, after: "60", note: "" } }),
    question({ id: "d", kind: "dropped", index: "КБ16", partner_index: null, name: { before: "Сборка 501", after: "Сборка 501" }, rows: [row("A", "1", "0", "removed")] })];
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Сравнить и решить: новая КБ партнёра" }));
  expect(screen.getByRole("button", { name: "Не добавлять" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Добавить КБ партнёра…" }));
  expect(screen.getByRole("button", { name: "Добавить КБ19" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Вернуться" }));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  fireEvent.click(screen.getByRole("button", { name: "Сравнить и решить: КБ16" }));
  expect(screen.getByText("этой КБ в списке больше нет")).toBeInTheDocument();
});

it("marks a run that differs", async () => {
  list = [question({ name: { before: "Сборка", after: "Сборка" }, run: { before: "60", after: "50", note: "" } })];
  show();
  const window_ = await openWindow();
  expect([...window_.querySelectorAll("mark")].map((item) => item.textContent)).toEqual(["60 шт", "50 шт"]);
});

it("shows every field accepting would write: % брака and the type next to the quantity, only when they change", async () => {
  list = [question({ rows: [
    { ...row("A", "1", "1", "changed"), scrap: { before: "0", after: "3" }, type: { before: "Соед", after: "Соед" } },
    { ...row("B", "0", "2", "added"), scrap: { before: null, after: "5" }, type: { before: null, after: "Провод" } },
    { ...row("C", "1", "0", "removed"), scrap: { before: "3", after: "3" }, type: { before: "Соед", after: "Соед" } },
  ] })];
  const { unmount } = show();
  const window_ = await openWindow();
  expect(within(window_).getAllByRole("columnheader").map((item) => item.textContent)).toEqual(["Комплектующее", "Ед.", "Сейчас на 1 шт", "Станет на 1 шт", "% брака", "Тип"]);
  expect(within(window_).getAllByRole("row").slice(1).map((item) => [...item.children].map((cell) => cell.textContent))).toEqual([
    ["A", "шт", "1", "1", "0 → 3", ""], ["B", "шт", "—", "2", "5", "Провод"], ["C", "шт", "1", "убрана", "", ""]]);
  unmount();
  list = [question()];  // the answer of the server before these fields
  show();
  expect(within(await openWindow()).getAllByRole("columnheader")).toHaveLength(4);
});
