import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { setRightsPrincipal } from "./rights";
import { TdIssuesPanel } from "./TdIssuesPanel";
import { openRouteSheetPrint, openStoPrint, openTdKitPrint } from "./tdPrint";
import type { TdFinding, TdIssue } from "./tdTypes";

vi.mock("./tdPrint", () => ({ openTdKitPrint: vi.fn(), openStoPrint: vi.fn(), openRouteSheetPrint: vi.fn() }));

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const person = (name = "", position = "") => ({ name, position });

function issue(over: Partial<TdIssue> = {}): TdIssue {
  return {
    id: "i1", version: 1, project_card_id: "c1", change_no: 0, status: "draft", status_label: "проект", etk_revision: 3,
    current_etk_revision: 3, has_changes: false, sequence_no: 1, org_code: "ФРАК", method_code: "85", litera: "О1",
    designations: { vtd: "ФРАК.60185.00001", mk: "", ke: "", ok: "", ok_tk: "", vm: "", vo: "" },
    signatories: { developer: person("Иванов И.И.", "Технолог"), checker: person("Петров П.П."), normcontrol: person("Сидоров С.С."), approver: person(), agreed_vp: person() },
    notice_no: "", reason: "", workshop: "Цех электромонтажа", site: "ЖУК",
    created_at: "2026-10-01T10:00:00+02:00", created_by: "u", approved_at: null, annulled_at: null, ...over,
  };
}

type Calls = { path: string; method: string; body: Record<string, unknown> | null }[];
function mount(issues: TdIssue[], findings: TdFinding[] = [], extra?: (path: string, method: string) => Response | undefined, etkIssued = true) {
  const calls: Calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    const custom = extra?.(path, method);
    if (custom) return custom;
    if (path.endsWith("/normcontrol")) return json({ findings });
    if (path.endsWith("/print")) return json({ issue: issues[0], card: {}, sto_sections: {}, changes: [], sto: { designation: "СТО", revision: "1" } });
    if (path.endsWith("/api/techcards/sto?doc=003")) return json({ designation: "СТО-003" });
    if (path.endsWith("/api/techcards/sto")) return json({ designation: "СТО" });
    if (path.endsWith("/td-kit") && method === "GET") return json({ etk_issued: etkIssued, etk_revision: etkIssued ? 3 : 0, issues });
    return json(issues[0], 201);
  });
  render(<TdIssuesPanel cardId="c1" canEdit />);
  return calls;
}

beforeEach(() => vi.clearAllMocks());
afterEach(() => { vi.restoreAllMocks(); setRightsPrincipal(null); });

it("lists issues with the column labels and dates as dd.mm.yyyy", async () => {
  mount([issue({ status: "active", status_label: "действует", approved_at: "2026-10-04T23:30:00+02:00", approved_local: "2026-10-05T00:30:00", change_no: 1 })]);
  expect(await screen.findByText("ФРАК.60185.00001")).toBeInTheDocument();
  for (const head of ["Обозначение", "Изм.", "Литера", "Статус", "Ревизия ЭТК", "Утверждён"]) expect(screen.getByRole("columnheader", { name: head })).toBeInTheDocument();
  expect(screen.getByText("действует")).toBeInTheDocument();
  expect(screen.getByText("05.10.2026")).toBeInTheDocument();
});

it("offers «Новый выпуск» only when the card has no issues", async () => {
  mount([]);
  expect(await screen.findByRole("button", { name: "Новый выпуск" })).toBeInTheDocument();
});

it("a draft ETK gets no «Новый выпуск»: the kit is issued from an issued ETK", async () => {
  mount([], [], undefined, false);
  expect(await screen.findByText(/Комплект ТД выпускается с выданной ЭТК/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Новый выпуск" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Оформить извещение" })).toBeNull();
});

it("after annulling the only issue the panel offers a notice to issue the kit again", async () => {
  mount([issue({ status: "annulled", status_label: "аннулирован", approved_at: "2026-10-05T12:00:00+02:00" })]);
  expect(await screen.findByText(/Действующего комплекта ТД нет/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Оформить извещение" }));
  const dialog = await screen.findByRole("dialog", { name: "Извещение об изменении" });
  expect(within(dialog).getByLabelText("№ извещения")).toBeInTheDocument();
});

it("an issue taken from a draft ETK says to issue the ETK and offers no signing or refresh that the server refuses", async () => {
  mount([issue({ etk_revision: 0, current_etk_revision: 0 })], [], undefined, false);
  expect(await screen.findByText("Выпуск снят с черновика ЭТК: выдайте ЭТК — снимок обновится сам.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Аннулировать" })).toBeInTheDocument();
  for (const name of ["Отправить на подпись", "Обновить снимок ЭТК"]) expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.queryByText(/сначала «Выдать ЭТК»/)).toBeNull();
});

it("after the ETK is issued such an issue asks for a snapshot refresh, signing stays hidden until then", async () => {
  mount([issue({ etk_revision: 0, current_etk_revision: 1 })]);
  expect(await screen.findByText(/Выпуск в работе снят с ревизии ЭТК 0, ЭТК — ревизия 1: обновите снимок ЭТК/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Обновить снимок ЭТК" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Отправить на подпись" })).toBeNull();
  expect(screen.queryByText(/выдайте ЭТК — снимок обновится сам/)).toBeNull();
});

it("a signing issue from a draft ETK can only go back to draft", async () => {
  mount([issue({ status: "signing", status_label: "на подписи", etk_revision: 0, current_etk_revision: 0 })], [], undefined, false);
  expect(await screen.findByRole("button", { name: "Вернуть в проект" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Утвердить" })).toBeNull();
});

it("when no issue was ever approved the panel says the next issue is still numbered as a change", async () => {
  mount([issue({ status: "annulled", status_label: "аннулирован", approved_at: null })]);
  expect(await screen.findByText("Действующего выпуска ещё не было. Следующий выпуск будет оформлен как изменение № 1 с извещением — так устроена нумерация.")).toBeInTheDocument();
  expect(screen.queryByText(/Выпустите комплект заново/)).toBeNull();
  expect(screen.getByRole("button", { name: "Оформить извещение" })).toBeInTheDocument();
});

it("annulling a never-approved draft tells which change number comes next; an approved history keeps the plain text", async () => {
  mount([issue({ id: "i2", change_no: 1 }), issue({ status: "annulled", status_label: "аннулирован", approved_at: null })]);
  fireEvent.click(await screen.findByRole("button", { name: "Аннулировать" }));
  const dialog = await screen.findByRole("dialog", { name: "Аннулировать выпуск" });
  expect(within(dialog).getByText(/будет оформлен как изменение № 2 с извещением/)).toBeInTheDocument();
});

it("annulling a draft after an approved issue does not speak of a never-released kit", async () => {
  mount([issue({ id: "i2", change_no: 1 }), issue({ status: "annulled", status_label: "аннулирован", approved_at: "2026-10-05T12:00:00+02:00" })]);
  fireEvent.click(await screen.findByRole("button", { name: "Аннулировать" }));
  const dialog = await screen.findByRole("dialog", { name: "Аннулировать выпуск" });
  expect(within(dialog).getByText(/в лист регистрации изменений не попадёт/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/Действующего выпуска ещё не было/)).toBeNull();
});

it("no second issue is offered while one is in work, even after an annulled one", async () => {
  mount([
    issue({ id: "i2", change_no: 1, status: "draft" }),
    issue({ status: "annulled", status_label: "аннулирован" }),
  ]);
  expect(await screen.findByRole("button", { name: "Отправить на подпись" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Оформить извещение" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Новый выпуск" })).toBeNull();
});

const annulledRun = (count: number) => Array.from({ length: count }, (_, index) => issue({
  id: `a${index}`, change_no: count - 1 - index, status: "annulled", status_label: "аннулирован",
  designations: { vtd: `ЮТНВ.40185.0000${index}`, mk: "", ke: "", ok: "", ok_tk: "", vm: "", vo: "" },
}));

it("history folds after 3 rows: the current issue first, annulled ones behind «История выпусков · N»", async () => {
  mount([issue({ id: "cur", change_no: 6, status: "active", status_label: "действует" }), ...annulledRun(6)]);
  const toggle = await screen.findByRole("button", { name: "История выпусков · 6" });
  expect(toggle).toHaveClass("secondary"); // кнопка, а не серый текст
  expect(toggle.querySelector(".td-chevron")).toHaveTextContent("▸");
  expect(screen.getAllByRole("row")).toHaveLength(2); // шапка + действующий
  expect(screen.getByRole("row", { selected: true })).toHaveTextContent("действует");
  fireEvent.click(toggle);
  expect(screen.getAllByRole("row")).toHaveLength(8);
  fireEvent.click(screen.getByText("ЮТНВ.40185.00003"));
  fireEvent.click(screen.getByRole("button", { name: "Свернуть историю выпусков" }));
  expect(screen.getAllByRole("row")).toHaveLength(2);
  expect(screen.getByRole("row", { selected: true })).toHaveTextContent("действует");
});

it("three issues or fewer are listed in full", async () => {
  mount([issue({ id: "cur", change_no: 2, status: "active", status_label: "действует" }), ...annulledRun(2)]);
  expect(await screen.findByText("ЮТНВ.40185.00001")).toBeInTheDocument();
  expect(screen.getAllByRole("row")).toHaveLength(4);
  expect(screen.queryByRole("button", { name: /История выпусков/ })).toBeNull();
});

it("annulment asks in an ERP window, not a browser dialog", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const calls = mount([issue({ status: "active", status_label: "действует", version: 5 })]);
  fireEvent.click(await screen.findByRole("button", { name: "Аннулировать" }));
  const dialog = await screen.findByRole("dialog", { name: "Аннулировать выпуск" });
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "Аннулировать выпуск" }));
  await waitFor(() => expect(calls.find((call) => call.path.endsWith("/status"))?.body).toEqual({ version: 5, to: "annulled" }));
});

it("a late answer for the previous card does not overwrite the current one", async () => {
  let release: (value: Response) => void = () => undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.includes("/projects/old/td-kit")) return new Promise<Response>((resolve) => { release = resolve; });
    if (path.endsWith("/td-kit")) return json({ etk_issued: true, etk_revision: 3, issues: [issue({ id: "new", status: "active", status_label: "действует" })] });
    return json({ findings: [] });
  });
  const view = render(<TdIssuesPanel cardId="old" canEdit />);
  view.rerender(<TdIssuesPanel cardId="new" canEdit />);
  expect(await screen.findByText("действует")).toBeInTheDocument();
  release(json({ etk_issued: false, etk_revision: 0, issues: [] }));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.getByText("действует")).toBeInTheDocument();
  expect(screen.queryByText(/выдать ЭТК/i)).toBeNull();
});

it("a new ETK revision from the screen reloads the block", async () => {
  let issued = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).endsWith("/td-kit")) return json({ etk_issued: issued, etk_revision: issued ? 1 : 0,
      issues: issued ? [issue({ status: "active", status_label: "действует", created_by: "система" })] : [] });
    return json({ findings: [] });
  });
  const view = render(<TdIssuesPanel cardId="c1" canEdit revision={0} />);
  expect(await screen.findByText(/сначала «Выдать ЭТК»/)).toBeInTheDocument();
  issued = true;
  view.rerender(<TdIssuesPanel cardId="c1" canEdit revision={1} />);
  expect(await screen.findByText("действует")).toBeInTheDocument();
  expect(screen.queryByText(/сначала «Выдать ЭТК»/)).toBeNull();
});

it("a normcontrol finding shows the operation code as a grey suffix, not inside the text", async () => {
  mount([issue()], [
    { code: "no_sto_section", severity: "warning", operation_key: "CTRL_VSWR_coax::A::", text: "Операция 19 «Контроль КСВН»: нет раздела СТО типовых дефектов" },
    { code: "no_time_norm", severity: "warning", operation_key: "CTRL_VSWR_coax::A::", text: "Операция 19 «Контроль КСВН»: не задана норма времени" },
  ]);
  const item = await screen.findByText(/нет раздела СТО/);
  expect(item.querySelector(".td-finding-op-code")).toHaveTextContent("CTRL_VSWR_coax");
  expect(screen.getByText(/не задана норма времени/).querySelector(".td-finding-op-code")).toBeNull(); // код — только где правят по коду
});

it("warns when the active kit lags behind the ETK and opens the notice form", async () => {
  mount([issue({ status: "active", status_label: "действует", has_changes: true, etk_revision: 3, current_etk_revision: 5 })]);
  expect(await screen.findByText("ЭТК изменилась (ревизия 5), действующий комплект — ревизия 3. Оформите извещение об изменении.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Оформить извещение" }));
  expect(await screen.findByRole("dialog", { name: "Извещение об изменении" })).toBeInTheDocument();
  expect(screen.getByLabelText("Причина изменения")).toBeInTheDocument();
});

it("disables «Отправить на подпись» while a blocking finding exists, warnings do not block", async () => {
  mount([issue()], [{ code: "x", severity: "blocking", operation_key: null, text: "Нет подписанта" }, { code: "y", severity: "warning", operation_key: null, text: "Нет эскиза" }]);
  expect(await screen.findByText("Нет подписанта")).toBeInTheDocument();
  expect(screen.getByText("блокирует")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Отправить на подпись" })).toBeDisabled();
});

it("sends to signing when only warnings exist and shows findings of a 422 refusal", async () => {
  const blocked: TdFinding = { code: "z", severity: "blocking", operation_key: null, text: "Нет литеры" };
  const calls = mount([issue()], [{ code: "y", severity: "warning", operation_key: null, text: "Нет эскиза" }],
    (path, method) => path.endsWith("/status") && method === "POST" ? json({ detail: { findings: [blocked] } }, 422) : undefined);
  const send = await screen.findByRole("button", { name: "Отправить на подпись" });
  await waitFor(() => expect(send).toBeEnabled());
  fireEvent.click(send);
  expect(await screen.findByText("Нет литеры")).toBeInTheDocument();
  expect(calls.find((call) => call.path.endsWith("/status"))?.body).toEqual({ version: 1, to: "signing" });
});

it("shows the buttons of a signing issue", async () => {
  mount([issue({ status: "signing", status_label: "на подписи" })]);
  expect(await screen.findByRole("button", { name: "Утвердить" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Вернуть в проект" })).toBeInTheDocument();
});

it("the form rejects a normcontroller who is also the developer", async () => {
  const calls = mount([issue()]);
  fireEvent.click(await screen.findByRole("button", { name: "Править" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText("Н. контроль: ФИО"), { target: { value: "иванов и.и." } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
  expect(await within(dialog).findByText(/Нормоконтролёр не может быть разработчиком/)).toBeInTheDocument();
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
});

it("the form requires notice and reason from the second issue on and saves with the version", async () => {
  const calls = mount([issue({ change_no: 1, version: 4, notice_no: "", reason: "" })]);
  fireEvent.click(await screen.findByRole("button", { name: "Править" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
  expect(await within(dialog).findByText("Укажите номер извещения об изменении.")).toBeInTheDocument();
  expect(within(dialog).getByText("Укажите причину изменения.")).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("№ извещения"), { target: { value: "ИЗВ-7" } });
  fireEvent.change(within(dialog).getByLabelText("Причина изменения"), { target: { value: "Замена контакта" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(calls.find((call) => call.method === "PUT")?.body).toMatchObject({
    version: 4, notice_no: "ИЗВ-7", reason: "Замена контакта", litera: "О1", workshop: "Цех электромонтажа", site: "ЖУК",
  }));
});

it("the form requires the workshop and the site; a new issue copies them from the previous one", async () => {
  const calls = mount([issue({ workshop: "", site: "" })]);
  fireEvent.click(await screen.findByRole("button", { name: "Править" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByLabelText("Цех")).toHaveValue("Цех электромонтажа"); // пустой цех — по умолчанию
  fireEvent.change(within(dialog).getByLabelText("Цех"), { target: { value: " " } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
  expect(await within(dialog).findByText("Укажите цех.")).toBeInTheDocument();
  expect(within(dialog).getByText("Выберите участок: ЦАР или ЖУК.")).toBeInTheDocument();
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
  fireEvent.change(within(dialog).getByLabelText("Цех"), { target: { value: "Цех сборки" } });
  fireEvent.change(within(dialog).getByLabelText("Участок"), { target: { value: "ЦАР" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(calls.find((call) => call.method === "PUT")?.body).toMatchObject({ workshop: "Цех сборки", site: "ЦАР" }));
});

it("the notice form takes the workshop and site of the latest issue", async () => {
  mount([issue({ status: "active", status_label: "действует", has_changes: true, current_etk_revision: 4 })]);
  fireEvent.click(await screen.findByRole("button", { name: "Оформить извещение" }));
  const dialog = await screen.findByRole("dialog", { name: "Извещение об изменении" });
  expect(within(dialog).getByLabelText("Цех")).toHaveValue("Цех электромонтажа");
  expect(within(dialog).getByLabelText("Участок")).toHaveValue("ЖУК");
});

it("marks automatic issues and hides the notice banner while a change is already in work", async () => {
  mount([
    issue({ id: "i2", change_no: 1, status: "draft", etk_revision: 5, current_etk_revision: 5, created_by: "система",
      designations: { vtd: "ФРАК.40185.00001 изм. 1", mk: "", ke: "", ok: "", ok_tk: "", vm: "", vo: "" } }),
    issue({ status: "active", status_label: "действует", has_changes: true, etk_revision: 3, current_etk_revision: 5 }),
  ]);
  expect(await screen.findByText("автоматически")).toBeInTheDocument();
  expect(screen.getAllByText("автоматически")).toHaveLength(1);
  expect(screen.queryByText(/Оформите извещение об изменении/)).toBeNull();
});

it("the first issue asks no notice", async () => {
  mount([]);
  fireEvent.click(await screen.findByRole("button", { name: "Новый выпуск" }));
  const dialog = await screen.findByRole("dialog", { name: "Новый выпуск комплекта ТД" });
  expect(within(dialog).queryByLabelText("№ извещения")).toBeNull();
});

it("print buttons call the print functions", async () => {
  mount([issue()]);
  fireEvent.click(await screen.findByRole("button", { name: "Печать комплекта ТД (ЕСТД)" }));
  await waitFor(() => expect(openTdKitPrint).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Печать СТО" }));
  await waitFor(() => expect(openStoPrint).toHaveBeenCalledTimes(1));
  // СТО-001 и СТО-003 — одним листом печати.
  expect(vi.mocked(openStoPrint).mock.calls[0][0]).toEqual([{ designation: "СТО" }, { designation: "СТО-003" }]);
  fireEvent.click(screen.getByRole("button", { name: "Сопроводительный лист" }));
  const dialog = await screen.findByRole("dialog", { name: "Сопроводительный лист" });
  fireEvent.change(within(dialog).getByLabelText("Заводской номер"), { target: { value: "17" } });
  fireEvent.change(within(dialog).getByLabelText("Партия"), { target: { value: "П-5" } });
  fireEvent.change(within(dialog).getByLabelText("Количество"), { target: { value: "10" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Печать" }));
  await waitFor(() => expect(openRouteSheetPrint).toHaveBeenCalledTimes(1));
  expect(vi.mocked(openRouteSheetPrint).mock.calls[0][1]).toEqual({ serial: "17", batch: "П-5", qty: "10" });
});

const asPrincipal = (permissions: Record<string, "view" | "edit" | "none">) =>
  ({ user: { id: "u", email: "", name: "", department: "" }, roles: ["operator"], access_level: "operator", permissions }) as Principal;

it("document print buttons are hidden without the «print» right and shown with it", async () => {
  setRightsPrincipal(asPrincipal({ print: "view" }));
  mount([issue({ status: "active", status_label: "действует" })]);
  expect(await screen.findByText("ФРАК.60185.00001")).toBeInTheDocument();
  for (const name of ["Печать СТО", "Печать комплекта ТД (ЕСТД)", "Сопроводительный лист"]) expect(screen.queryByRole("button", { name })).toBeNull();
});

it("«print» on edit shows the document print buttons", async () => {
  setRightsPrincipal(asPrincipal({ print: "edit" }));
  mount([issue({ status: "active", status_label: "действует" })]);
  expect(await screen.findByRole("button", { name: "Печать комплекта ТД (ЕСТД)" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Печать СТО" })).toBeInTheDocument();
});

it("TC-05 (обход 21.12): an annulled issue offers no kit or route-sheet print and says why", async () => {
  mount([issue({ status: "annulled", status_label: "аннулирован" })]);
  expect(await screen.findByText("Выпуск аннулирован — не печатается")).toBeInTheDocument();
  for (const name of ["Печать комплекта ТД (ЕСТД)", "Сопроводительный лист"]) expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.getByRole("button", { name: "Печать СТО" })).toBeInTheDocument();  // the standard is not the issue
});
