import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState, type JSX } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RecordWindow, type RecordEdit } from "./RecordWindow";
import { ApiError, identityApi, referencesApi, type TechOperationRecord } from "./api";
import { yesNoWords } from "./recordChoices";
import { yesNoChoices } from "./ReferencesPage";
import { RecordArchiveWindow } from "./RecordArchive";
import { groupRecordFields, recordGroup, recordWindowSize, refusedFields } from "./recordFields";

/* Окно записи «Базы данных» по стандарту окна (RD8): группы полей, одна главная кнопка с числом правок, вопрос при
   уходе с несохранённым, ошибка под полем, запись, которую поменяли, пока шла правка. */

const title = (field: string) => field;
const BASE = { "Производитель": "JST", "Серия": "CZ", "Артикул контакта (катушка)": "SCZH-003T-P0.5", "От AWG": "30", "До AWG": "28",
  "Высота обжима проводника, мм": "0,46", "Аппликатор": "", "Поставщик": "", "Примечание": "" };

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function Host({ onSave, initial = BASE, isNew = false, onCopy }: {
  onSave: (edits: RecordEdit[]) => Promise<void>; initial?: Record<string, string>; isNew?: boolean; onCopy?: (values: Record<string, string>) => void;
}) {
  const [values, setValues] = useState(initial);
  const [open, setOpen] = useState(true);
  if (!open) return <p>закрыто</p>;
  return <>
    <button type="button" onClick={() => setValues({ ...values, "Серия": "CZ-2", "От AWG": "26" })}>коллега правит</button>
    <RecordWindow label="Запись: SCZH-003T-P0.5" title="SCZH-003T-P0.5" crumb="База данных · Терминалы · серия JST CZ" values={values} isNew={isNew}
      groups={groupRecordFields(Object.keys(values), title)} fieldTitle={title} onSave={onSave} onCopy={onCopy}
      required={(field) => field.startsWith("Артикул")}
      onStale={() => setValues((now) => ({ ...now, "Серия": "CZ-2", "От AWG": "26" }))} close={() => setOpen(false)} />
  </>;
}

describe("recordFields", () => {
  it("groups the fields as the list's columns: identification, size, crimp, supply, documents", () => {
    expect(groupRecordFields(Object.keys(BASE), title).map((group) => [group.title, group.fields])).toEqual([
      ["Основное", ["Производитель", "Серия", "Артикул контакта (катушка)"]],
      ["Размеры и конструкция", ["От AWG", "До AWG"]],
      ["Обжим", ["Высота обжима проводника, мм", "Аппликатор"]],
      ["Поставка", ["Поставщик"]],
      ["Документы и источник", ["Примечание"]],
    ]);
    expect(recordGroup("Артикул поставщика")).toBe("Поставка");
    expect(recordGroup("Ссылка на datasheet на сайте производителя")).toBe("Документы и источник");
    expect([recordWindowSize(5), recordWindowSize(12), recordWindowSize(28)]).toEqual(["s", "m", "l"]);
  });

  it("reads the server's refusal by field (key or caption) and tells a stale record", () => {
    const keys = ["От AWG", "L1"];
    expect(refusedFields("Не записано ничего — отклонено полей: 2; От AWG: укажите номер AWG; L1: запись уже поменяли — откройте её заново", keys, title))
      .toEqual({ fields: { "От AWG": "укажите номер AWG", L1: "запись уже поменяли — откройте её заново" }, rest: "", stale: true });
    expect(refusedFields("Нет связи с ERP", keys, title)).toEqual({ fields: {}, rest: "Нет связи с ERP", stale: false });
  });
});

describe("RecordWindow", () => {
  it("has a header with the record and where it is, grouped fields, «Отмена» and one «Сохранить N правок» at the bottom right", async () => {
    const save = vi.fn(async () => undefined);
    render(<Host onSave={save} />);
    const dialog = screen.getByRole("dialog", { name: "Запись: SCZH-003T-P0.5" });
    expect(within(dialog).getByText("База данных · Терминалы · серия JST CZ")).toBeInTheDocument();
    expect(within(dialog).getAllByRole("heading", { level: 3 }).map((head) => head.textContent)).toEqual(["Основное", "Размеры и конструкция", "Обжим", "Поставка", "Документы и источник"]);
    expect(within(dialog).getByRole("button", { name: "Сохранить" })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("От AWG"), { target: { value: "32" } });
    fireEvent.change(within(dialog).getByLabelText("Аппликатор"), { target: { value: "S7" } });
    const foot = dialog.querySelector(".rw-foot") as HTMLElement;
    expect(within(foot).getAllByRole("button").map((button) => button.textContent)).toEqual(["Отмена", "Сохранить 2 правки"]);
    fireEvent.click(within(foot).getByRole("button", { name: /^Сохранить 2/ }));
    await waitFor(() => expect(save).toHaveBeenCalledWith([{ field: "От AWG", old: "30", value: "32" }, { field: "Аппликатор", old: "", value: "S7" }], expect.anything()));
  });

  it("asks before Esc or × throws away what was typed; without input it closes at once", () => {
    render(<Host onSave={async () => undefined} />);
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(screen.getByRole("dialog", { name: "Несохранённые правки" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
    expect(screen.getByLabelText("Серия")).toHaveValue("CZ-1");
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ" } });
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(screen.getByText("закрыто")).toBeInTheDocument();
  });

  it("puts the server's refusal under its field and keeps the window", async () => {
    render(<Host onSave={async () => { throw new Error("От AWG: укажите номер AWG — целое число не меньше нуля, а не «abc»"); }} />);
    fireEvent.change(screen.getByLabelText("От AWG"), { target: { value: "abc" } });
    fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1/ }));
    expect(await screen.findByText("укажите номер AWG — целое число не меньше нуля, а не «abc»")).toHaveClass("rw-error");
    expect(screen.getAllByRole("alert").map((node) => node.textContent).join("|")).toMatch(/Не сохранено: исправьте 1\sполе — «От AWG»\./);
    expect(screen.getByLabelText("От AWG")).toHaveAttribute("aria-invalid", "true");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("От AWG")));
  });

  it("a record changed meanwhile: reads it again, keeps the typed value, lists the change and makes writing over the colleague its own button", async () => {
    const save = vi.fn(async (edits: RecordEdit[]) => {
      if (edits.some((edit) => edit.field === "От AWG" && edit.old === "30")) throw Object.assign(new Error("Не записано ничего — отклонено полей: 1; От AWG: запись уже поменяли — откройте её заново"), { status: 409 });
    });
    render(<Host onSave={save} />);
    fireEvent.change(screen.getByLabelText("От AWG"), { target: { value: "24" } });
    fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1/ }));
    const note = await screen.findByRole("alert", { name: "Что изменилось" });
    expect(note).toHaveTextContent("Серия: «CZ» → «CZ-2»");
    expect(note).toHaveTextContent("От AWG: «30» → «26» — вы тоже правили это поле");
    expect(screen.getByLabelText("Серия")).toHaveValue("CZ-2"); // untouched — the colleague's value
    expect(screen.getByLabelText("От AWG")).toHaveValue("24"); // typed — kept
    expect(screen.getByText(/у коллеги: «26» · у вас: «24»/)).toBeInTheDocument();
    expect(screen.queryByText(/запись уже поменяли/)).toBeNull(); // no red error: the clash is the choice under the field
    expect(screen.queryByText(/^Не сохранено: исправьте/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить поверх чужих правок (1)" }));
    await waitFor(() => expect(save).toHaveBeenLastCalledWith([{ field: "От AWG", old: "26", value: "24" }], expect.anything()));
  });

  it("a new record needs its key; «Копировать» opens a copy of a saved one", async () => {
    const save = vi.fn(async () => undefined);
    const copy = vi.fn();
    const blank = Object.fromEntries(Object.keys(BASE).map((key) => [key, ""]));
    const { unmount } = render(<Host onSave={save} initial={blank} isNew />);
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
    expect(await screen.findByText("Обязательное поле: по нему запись ищут и узнают.")).toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();
    unmount();
    render(<Host onSave={save} onCopy={copy} />);
    fireEvent.click(screen.getByRole("button", { name: "Копировать" }));
    expect(copy).toHaveBeenCalledWith(BASE);
  });
});

/* REF-W17: «такая деталь уже есть» открывает ту деталь, набранное остаётся. */
const OTHER: TechOperationRecord = { id: "r-9", tab: "ter", display_text: "JST | CZ", source_sheet: "БД.ТЕР",
  fields: { "Производитель": "JST", "Серия": "CZ", "Артикул контакта (катушка)": "SCZH-003T-P0.5", "От AWG": "30" } };
const taken = (patch: Record<string, unknown> = {}) => new ApiError("Запись с артикулом «sczh-003t-p0.5» уже есть в базе — откройте имеющуюся", 422, undefined,
  { detail: "x", existing: { id: "r-9", tab: "ter", article: "SCZH-003T-P0.5", archived: false, ...patch } });
const NEW = { "Производитель": "", "Серия": "", "Артикул контакта (катушка)": "" };

const signedIn = (permissions: Record<string, "view" | "edit"> = { erpref: "edit" }) =>
  vi.spyOn(identityApi, "me").mockResolvedValue({ permissions } as never);

describe("REF-W17: «Открыть …» under a refusal «already there»", () => {
  beforeEach(() => { signedIn(); });

  async function refused(reason: Error, onStale = vi.fn()) {
    const save = vi.fn(async () => { throw reason; });
    const view = render(<RecordWindow label="Новая запись: Терминалы" title="Новая запись" crumb="База данных · Терминалы" values={NEW} isNew
      groups={groupRecordFields(Object.keys(NEW), title)} fieldTitle={title} onSave={save} onStale={onStale} close={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Артикул контакта (катушка)"), { target: { value: "sczh-003t-p0.5" } });
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
    await screen.findByRole("alert");
    return { onStale, view };
  }

  it("opens that record over the typed one, saves it, and the typed input is still there", async () => {
    const read = vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, columns: Object.keys(OTHER.fields), records: [OTHER] });
    const edit = vi.spyOn(referencesApi, "editRecord").mockResolvedValue(OTHER);
    const { onStale } = await refused(taken());
    fireEvent.click(screen.getByRole("button", { name: "Открыть SCZH-003T-P0.5" })); // as the row writes it, not as typed
    const other = await screen.findByRole("dialog", { name: "Запись: SCZH-003T-P0.5" });
    expect(read).toHaveBeenCalledWith("ter", "", 5000, false, false);
    expect(within(other).getByLabelText("От AWG")).toHaveValue("30");
    fireEvent.change(within(other).getByLabelText("От AWG"), { target: { value: "28" } });
    fireEvent.click(within(other).getByRole("button", { name: /^Сохранить/ }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("r-9", [{ field: "От AWG", old: "30", value: "28" }]));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Запись: SCZH-003T-P0.5" })).toBeNull());
    expect(onStale).toHaveBeenCalled(); // the list is read again
    expect(screen.getByLabelText("Артикул контакта (катушка)")).toHaveValue("sczh-003t-p0.5");
    expect(screen.getByLabelText("Серия")).toHaveValue("CZ");
  });

  const openOther = async (record: TechOperationRecord = OTHER) => {
    fireEvent.click(screen.getByRole("button", { name: "Открыть SCZH-003T-P0.5" }));
    return within(await screen.findByRole("dialog", { name: "Запись: SCZH-003T-P0.5" }));
  };

  it("a 409 re-reads the opened record, keeps what was typed and saves over the fresh value", async () => {
    const fresh = { ...OTHER, fields: { ...OTHER.fields, "Серия": "CZ-2" } };
    const read = vi.spyOn(referencesApi, "techOperations")
      .mockResolvedValueOnce({ metadata: null, records: [OTHER] }).mockResolvedValue({ metadata: null, records: [fresh] });
    const edit = vi.spyOn(referencesApi, "editRecord")
      .mockRejectedValueOnce(new ApiError("Не записано ничего — отклонено полей: 1; От AWG: запись уже поменяли — откройте её заново", 409))
      .mockResolvedValue(fresh);
    await refused(taken());
    const other = await openOther();
    fireEvent.change(other.getByLabelText("От AWG"), { target: { value: "28" } });
    fireEvent.click(other.getByRole("button", { name: /^Сохранить/ }));
    await waitFor(() => expect(other.getByLabelText("Серия")).toHaveValue("CZ-2")); // read again
    expect(read).toHaveBeenCalledTimes(2);
    expect(other.getByLabelText("От AWG")).toHaveValue("28"); // the typed text stays
    fireEvent.click(other.getByRole("button", { name: /^Сохранить/ }));
    await waitFor(() => expect(edit).toHaveBeenLastCalledWith("r-9", [{ field: "От AWG", old: "30", value: "28" }]));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Запись: SCZH-003T-P0.5" })).toBeNull());
  });

  it("builds the choice lists and locks for the opened record, not for the new one that was refused", async () => {
    const stored = { ...OTHER, fields: { ...OTHER.fields, "С зачисткой": "да", "Тип контакта": "Female" } };
    vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, records: [stored] });
    signedIn({ erprefadd: "edit", erpref: "view" });
    await refused(taken());
    const other = await openOther();
    const yesNo = other.getByLabelText("С зачисткой") as HTMLSelectElement;
    expect([...yesNo.options].map((option) => option.textContent)).toEqual(["—", "да", "нет"]);
    expect(other.getByLabelText("Тип контакта").tagName).toBe("SELECT");
    expect(other.getByLabelText("Артикул контакта (катушка)")).toHaveAttribute("readonly"); // add-only: the name stays
    expect(other.getByLabelText("От AWG")).not.toHaveAttribute("readonly");
  });

  it("leaves the name open to the one who may rename", async () => {
    vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, records: [OTHER] });
    await refused(taken());
    expect((await openOther()).getByLabelText("Артикул контакта (катушка)")).not.toHaveAttribute("readonly");
  });

  it("shows the text alone when the server names no row (an old server)", async () => {
    await refused(new ApiError("Запись с артикулом «SCZH-003T-P0.5» уже есть в базе", 422, undefined, { detail: "x" }));
    expect(screen.getByRole("alert")).toHaveTextContent("уже есть в базе");
    expect(screen.queryByRole("button", { name: /^Открыть/ })).toBeNull();
  });

  it("drops the button once the person types again", async () => {
    await refused(taken());
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ-2" } });
    expect(screen.queryByRole("button", { name: /^Открыть/ })).toBeNull();
  });

  it("opens nothing when the list answers after the refusal is gone", async () => {
    let answer: (value: { metadata: null; records: TechOperationRecord[] }) => void = () => undefined;
    vi.spyOn(referencesApi, "techOperations").mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    await refused(taken());
    fireEvent.click(screen.getByRole("button", { name: "Открыть SCZH-003T-P0.5" }));
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ-3" } });
    answer({ metadata: null, records: [OTHER] });
    await waitFor(() => expect(screen.queryByRole("button", { name: /Открываю/ })).toBeNull());
    expect(screen.queryByRole("dialog", { name: "Запись: SCZH-003T-P0.5" })).toBeNull();
  });

  it("says so when the named row is in the list no more", async () => {
    vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, records: [] });
    await refused(taken());
    fireEvent.click(screen.getByRole("button", { name: "Открыть SCZH-003T-P0.5" }));
    expect(await screen.findByText("Этой записи в списке уже нет — обновите страницу.")).toBeInTheDocument();
  });

  it("an archived row opens in «Вернуть из архива»", async () => {
    const archived = { ...OTHER, archived: true, archive_reason: "дубль", archive_by: "Мастер", archive_at: "2026-12-01T10:00:00Z" };
    const read = vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, records: [archived] });
    vi.spyOn(referencesApi, "recordReturnPlan").mockResolvedValue({ brought: [] });
    vi.spyOn(referencesApi, "recordReissue").mockResolvedValue({ cards: [], checked: 0, total: 0, more: 0, auto: true, touches: false } as never);
    await refused(taken({ archived: true }));
    fireEvent.click(screen.getByRole("button", { name: "Открыть SCZH-003T-P0.5 в архиве" }));
    const window_ = await screen.findByRole("dialog", { name: /^Вернуть из архива: SCZH-003T-P0.5/ });
    expect(read).toHaveBeenCalledWith("ter", "", 5000, false, true);
    expect(window_).toHaveTextContent("дубль");
  });
});

it("the yes/no words of an opened record are those of «Терминалы»", () => {
  for (const stored of ["", "TRUE", "FALSE", "да", "Нет", "yes", "иногда"]) expect(yesNoWords(stored)).toEqual(yesNoChoices(stored));
});

it("REF-W17: «В архив» refused because the part has another row opens that row", async () => {
  signedIn();
  vi.spyOn(referencesApi, "recordReturnPlan").mockResolvedValue({ brought: [], refused: "Деталь «X» есть и другой строкой",
    existing: { id: "r-9", tab: "ter", article: "SCZH-003T-P0.5", archived: false } } as never);
  vi.spyOn(referencesApi, "techOperations").mockResolvedValue({ metadata: null, records: [OTHER] });
  render(<RecordArchiveWindow target={{ id: "r-1", name: "X", mayRefuse: true }} onDone={vi.fn()} close={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть SCZH-003T-P0.5" }));
  expect(await screen.findByRole("dialog", { name: "Запись: SCZH-003T-P0.5" })).toBeInTheDocument();
});

/* Leftovers of the record windows (27.12.2026): a custom editor inside a group, and a window that says what happened
   when the read after a 409 brought nothing. */
describe("RecordWindow: own editors inside a group", () => {
  const show = (inGroup: Record<string, JSX.Element>) => render(<RecordWindow label="Запись" title="Запись" crumb="База данных" values={{ "Серия": "CZ" }} isNew={false}
    groups={[{ title: "Основное", fields: ["Серия"] }]} fieldTitle={title} inGroup={inGroup} onSave={async () => undefined} close={() => undefined} />);

  it("stands at the top of its group, before the fields", () => {
    show({ "Основное": <button type="button">свой редактор</button> });
    const group = screen.getByRole("region", { name: "Основное" });
    const own = within(group).getByRole("button", { name: "свой редактор" });
    expect(own.compareDocumentPosition(within(group).getByLabelText("Серия")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("is not lost when the window has no such group", () => {
    show({ "Поставка": <button type="button">свой редактор</button> });
    expect(within(screen.getByRole("region", { name: "Поставка" })).getByRole("button", { name: "свой редактор" })).toBeInTheDocument();
  });
});

describe("RecordWindow: a 409 whose re-read brings nothing is said, the typed text stays", () => {
  const stale = () => Promise.reject(Object.assign(new Error("Запись изменили"), { status: 409 }));
  const open = (onStale?: () => Promise<unknown> | void, save: () => Promise<void> = stale) => {
    render(<RecordWindow label="Запись" title="Запись" crumb="База данных" values={{ "Серия": "CZ" }} isNew={false}
      groups={[{ title: "Основное", fields: ["Серия"] }]} fieldTitle={title} onSave={save} onStale={onStale} close={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ-1" } });
    fireEvent.click(screen.getByRole("button", { name: /^Сохранить/ }));
  };
  const said = (text: RegExp) => waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(text));

  it.each([
    ["the read throws its words", () => Promise.reject(new Error("запись ушла в архив")), /Не сохранено: запись ушла в архив/],
    ["the read brings the same values (a list that did not read, a record that left it)", () => Promise.resolve(), /новые значения в окно не пришли — закройте и откройте запись/],
    ["there is nothing to read with", undefined, /новые значения в окно не пришли — закройте и откройте запись/],
  ] as const)("%s", async (_name, onStale, words) => {
    open(onStale);
    await said(words);
    expect(screen.queryByText(/читаем её заново/)).toBeNull();
    expect(screen.getByLabelText("Серия")).toHaveValue("CZ-1");
  });

  const slowRead = () => {
    const read = { resolve: () => undefined as void, reject: (_reason: Error) => undefined as void };
    open(() => new Promise<void>((resolve, reject) => { read.resolve = resolve; read.reject = reject; }));
    return read;
  };
  const typeOn = () => fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ-12" } });

  it.each([
    ["a failed read", (read: ReturnType<typeof slowRead>) => read.reject(new Error("не удалось перечитать — закройте и откройте запись")), /не удалось перечитать/],
    ["a read with nothing new", (read: ReturnType<typeof slowRead>) => read.resolve(), /новые значения в окно не пришли/],
  ] as const)("typing during the re-read takes the banner away, %s is said all the same", async (_name, answer, words) => {
    const read = slowRead();
    await said(/читаем её заново/);
    typeOn();
    expect(screen.queryByRole("alert")).toBeNull();
    answer(read);
    await said(words);
    expect(screen.getByLabelText("Серия")).toHaveValue("CZ-12");
  });

  it("fresh values that arrive while typing say it themselves: «Что изменилось», no failure words", async () => {
    let fresh: () => void = () => undefined;
    function Fresh() {
      const [values, setValues] = useState({ "Серия": "CZ" });
      return <RecordWindow label="Запись" title="Запись" crumb="База данных" values={values} isNew={false} groups={[{ title: "Основное", fields: ["Серия"] }]}
        fieldTitle={title} onSave={stale} onStale={() => new Promise<void>((resolve) => { fresh = () => { setValues({ "Серия": "CZ-9" }); resolve(); }; })} close={() => undefined} />;
    }
    render(<Fresh />);
    fireEvent.change(screen.getByLabelText("Серия"), { target: { value: "CZ-1" } });
    fireEvent.click(screen.getByRole("button", { name: /^Сохранить/ }));
    await said(/читаем её заново/);
    typeOn();
    fresh();
    expect(await screen.findByRole("alert", { name: "Что изменилось" })).toHaveTextContent("Серия: «CZ» → «CZ-9»");
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(screen.queryByText(/Не сохранено/)).toBeNull();
  });

  it("the read of an earlier save says nothing over a later one", async () => {
    let read: () => void = () => undefined;
    const save = vi.fn<() => Promise<void>>().mockImplementationOnce(stale).mockRejectedValue(new Error("Нет связи с ERP"));
    open(() => new Promise<void>((resolve) => { read = resolve; }), save);
    await said(/читаем её заново/);
    fireEvent.click(screen.getByRole("button", { name: /^Сохранить/ }));
    await said(/Нет связи с ERP/);
    read();
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(screen.getByRole("alert")).toHaveTextContent("Нет связи с ERP");
    expect(screen.getByRole("alert")).not.toHaveTextContent("не пришли");
  });

  it("a select names its error", async () => {
    render(<RecordWindow label="Запись" title="Запись" crumb="База данных" values={{ "С зачисткой": "" }} isNew={false}
      groups={[{ title: "Обжим", fields: ["С зачисткой"] }]} fieldTitle={title} options={() => [{ value: "", label: "—" }, { value: "TRUE", label: "да" }]}
      onSave={async () => { throw new Error("С зачисткой: только да или нет"); }} close={() => undefined} />);
    fireEvent.change(screen.getByLabelText("С зачисткой"), { target: { value: "TRUE" } });
    fireEvent.click(screen.getByRole("button", { name: /^Сохранить/ }));
    await screen.findByText("только да или нет");
    expect(screen.getByLabelText("С зачисткой")).toHaveAccessibleDescription("только да или нет");
  });
});

describe("«Открыть …»: the opened record changed meanwhile and cannot be read again", () => {
  beforeEach(() => { signedIn(); });
  const answers = (records: TechOperationRecord[]) => ({ metadata: null, records });

  it.each([
    ["the read fails", () => Promise.reject(new Error("503")), () => Promise.reject(new Error("503")), /не удалось перечитать — закройте и откройте запись/],
    ["a colleague archived it", () => Promise.resolve(answers([])), () => Promise.resolve(answers([{ ...OTHER, archived: true }])), /запись ушла в архив/],
    ["it left the list", () => Promise.resolve(answers([])), () => Promise.resolve(answers([])), /записи в списке больше нет/],
  ] as const)("%s: said in its window, the input stays", async (_name, active, withArchived, words) => {
    const read = vi.spyOn(referencesApi, "techOperations").mockResolvedValueOnce(answers([OTHER]))
      .mockImplementation((_tab, _query, _limit, _family, archived) => (archived ? withArchived() : active()));
    vi.spyOn(referencesApi, "editRecord").mockRejectedValue(new ApiError("Запись изменили", 409));
    render(<RecordWindow label="Новая запись: Терминалы" title="Новая запись" crumb="База данных · Терминалы" values={NEW} isNew
      groups={groupRecordFields(Object.keys(NEW), title)} fieldTitle={title} onSave={async () => { throw taken(); }} close={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Артикул контакта (катушка)"), { target: { value: "sczh-003t-p0.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
    fireEvent.click(await screen.findByRole("button", { name: "Открыть SCZH-003T-P0.5" }));
    const other = within(await screen.findByRole("dialog", { name: "Запись: SCZH-003T-P0.5" }));
    fireEvent.change(other.getByLabelText("От AWG"), { target: { value: "28" } });
    fireEvent.click(other.getByRole("button", { name: /^Сохранить/ }));
    await waitFor(() => expect(other.getByRole("alert")).toHaveTextContent(words));
    expect(other.queryByText(/читаем её заново/)).toBeNull();
    expect(other.getByLabelText("От AWG")).toHaveValue("28");
    expect(read).toHaveBeenCalled();
  });
});
