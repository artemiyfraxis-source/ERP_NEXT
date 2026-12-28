import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { kitsetsApi, type KitsetAssembly, type KitsetCard } from "./api";
import { KdFilesWindow } from "./KdFilesWindow";
import { KbTable, LAST_KB_HINT } from "./ProjectSostavTab";

/** Пункт «⋯» строки КБ. */
const action = (index: string, name: string | RegExp) => {
  if (!screen.queryByRole("menu", { name: `Действия с ${index}` })) fireEvent.click(screen.getByRole("button", { name: `Действия с ${index}` }));
  return screen.getByRole("menuitem", { name });
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const assembly = (index: string, patch: Partial<KitsetAssembly> = {}): KitsetAssembly => ({
  index, name: `Жгут ${index}`, run: 5, components: [], kd: [], techcard: null, stage: null, ...patch,
} as unknown as KitsetAssembly);
const card = (assemblies: KitsetAssembly[]): KitsetCard => ({
  project: "713К.4", customer: "", calc_source: "", updated_at: "", updated_by: "", version: 3, status: "Новый", blocker: "",
  stages: ["Новый"], review_values: [], assemblies,
});
const show = (assemblies: KitsetAssembly[], reload = vi.fn(async () => undefined), { openDrawing = vi.fn(), canEdit = true } = {}) => render(<KbTable card={card(assemblies)} now={null} canEdit={canEdit} canGen={canEdit} reload={reload} toShipment={() => vi.fn()}
  setNote={vi.fn()} setError={vi.fn()} setWarning={vi.fn()} openGen={vi.fn()} openTc={vi.fn()} openDrawing={openDrawing} />);
/** Та же таблица без права правки. */
const look = (assemblies: KitsetAssembly[]) => show(assemblies, undefined, { canEdit: false });

it("the last live КБ cannot be taken off the order: the button is disabled with the hint (PRJ-12)", () => {
  show([assembly("КБ1")]);
  // Серый пункт: на планшете наведения нет, причину показывает окно по нажатию, а не подсказка.
  const item = action("КБ1", "Снять с заказа…");
  expect(item.querySelector(".muted")).not.toBeNull();
  fireEvent.click(item);
  expect(screen.getByRole("dialog", { name: "Эту КБ снять нельзя" })).toHaveTextContent(LAST_KB_HINT);
  expect(screen.queryByRole("dialog", { name: /Снять КБ1 с заказа/ })).toBeNull();
});

it("with two live КБ both can be taken off; an excluded one leaves the other as the last", () => {
  const { unmount } = show([assembly("КБ1"), assembly("КБ2")]);
  fireEvent.click(action("КБ1", "Снять с заказа…"));
  expect(screen.getByRole("dialog", { name: "Снять с заказа КБ1" })).toBeTruthy();
  unmount();
  show([assembly("КБ1"), assembly("КБ2", { excluded: { who: "A", at: "2026-12-01T10:00:00", reason: "x" } })]);
  fireEvent.click(action("КБ1", "Снять с заказа…"));
  expect(screen.getByRole("dialog", { name: "Эту КБ снять нельзя" })).toBeTruthy();
  expect(action("КБ2", "Вернуть в заказ…")).toBeTruthy();
  expect(screen.getByRole("menu", { name: "Действия с КБ2" }).querySelectorAll("button")).toHaveLength(1);
});

it("unlinking a КД asks in an ERP window, not window.confirm, and only then deletes (PRJ-13)", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const remove = vi.spyOn(kitsetsApi, "removeDocument").mockResolvedValue({ res: { deleted: 1 } });
  const reload = vi.fn(async () => undefined);
  show([assembly("КБ1", { kd: [{ id: "d1", name: "КБ1 — чертёж.pdf", kind: "drawing", stored: true, url: "" }] as unknown as KitsetAssembly["kd"] })], reload);
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 1\sфайл/ }));
  fireEvent.click(screen.getByRole("button", { name: "Отвязать КД чертёж.pdf" }));
  // Окно называет файл: у КБ их бывает несколько.
  expect(screen.getByRole("dialog", { name: "Отвязать «чертёж.pdf» от КБ1" })).toHaveTextContent("«чертёж.pdf»");
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Отвязать КД" }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith("713К.4", "d1"));
  expect(confirm).not.toHaveBeenCalled();
  await waitFor(() => expect(reload).toHaveBeenCalled());
});

const docs = (names: string[]) => names.map((name, i) => ({ id: `d${i}`, name: `КБ1 — ${name}`, kind: "drawing", stored: true, url: "", uploaded_at: "2026-12-10T10:00:00" })) as unknown as KitsetAssembly["kd"];

it("КД in a row is one counter; the file list, «＋ файл» and «Создать в редакторе» live in a window (PRJ-18)", () => {
  show([assembly("КБ1", { kd: docs(["a.pdf", "b.pdf", "c.pdf", "d.pdf"]) }), assembly("КБ2")]);
  expect(screen.queryByRole("link", { name: "a.pdf" })).toBeNull();
  expect(screen.queryByText("Создать в редакторе")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 4\sфайла/ }));
  const window = screen.getByRole("dialog", { name: "КД КБ1" });
  expect(window).toHaveTextContent(/КД КБ1 — 4\sфайла/);
  expect(screen.getByRole("link", { name: "a.pdf" })).toHaveClass("kd-link");
  expect(screen.getByRole("button", { name: "＋ файл" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Создать в редакторе" })).toBeInTheDocument();
});

it("a КБ without КД: «Добавить КД» picks a file at once; the window with the editor is in «⋯»; a reader sees «нет»", () => {
  const { unmount } = show([assembly("КБ1"), assembly("КБ2")]);
  const pick = vi.spyOn(screen.getByTestId("kd-file"), "click");
  fireEvent.click(screen.getByRole("button", { name: "Добавить КД КБ1" }));
  expect(pick).toHaveBeenCalledTimes(1);
  fireEvent.click(action("КБ1", "Файлы и чертёж КД…"));
  expect(screen.getByRole("dialog", { name: "КД КБ1" })).toHaveTextContent("файлов нет");
  unmount();
  look([assembly("КБ1")]);
  expect(screen.queryByRole("button", { name: /КД/ })).toBeNull();
  expect(screen.getAllByRole("cell", { name: "нет" }).length).toBeGreaterThan(0);
});

const URL_KD = `/api/techcards/kitsets/${encodeURIComponent("713К.4")}/kd/${encodeURIComponent("КБ1")}`;
const kd = (...items: Array<[string, string?]>) => items.map(([name, kind = "file"], i) => ({ id: `d${i}`, name, kind, stored: true, url: null, uploaded_at: "2026-12-10T10:00:00" })) as unknown as KitsetAssembly["kd"];

it("«Открыть КД» opens the whole КД as one PDF in a new tab; the count and «＋» stay beside it (owner 28.12.2026)", () => {
  show([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"], ["КБ1 — фото.png"]) }), assembly("КБ2")]);
  const open = screen.getByRole("link", { name: "Открыть КД КБ1" });
  expect(open).toHaveTextContent("Открыть КД");
  expect(open).toHaveAttribute("href", URL_KD);
  expect(open).toHaveAttribute("target", "_blank");
  expect(open.closest("td")).toHaveTextContent(/2\sфайла/); // число — со словом и не единственный вход
  expect(screen.queryByRole("button", { name: /Чертёж жгута/ })).toBeNull();
  const pick = vi.spyOn(screen.getByTestId("kd-file"), "click");
  fireEvent.click(screen.getByRole("button", { name: "Добавить файл КД КБ1" }));
  expect(pick).toHaveBeenCalledTimes(1);
});

it("the row menu starts with «Открыть КД» — the tablet hides the column", () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  show([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"]) }), assembly("КБ2")]);
  fireEvent.click(action("КБ1", "Открыть КД"));
  expect(open).toHaveBeenCalledWith(URL_KD, "_blank", "noopener");
  action("КБ1", "Открыть КД");
  expect(screen.getAllByRole("menuitem")[0]).toHaveTextContent("Открыть КД");
});

it("a harness drawing is one press away: «Чертёж» beside the files, «Открыть КД» itself when it is the only КД", () => {
  const openDrawing = vi.fn();
  show([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"], ["Чертёж жгута", "harness"]) }), assembly("КБ2", { kd: kd(["Чертёж жгута", "harness"]) }),
    assembly("КБ3", { kd: kd(["Чертёж жгута", "harness_unlinked"]) })], undefined, { openDrawing });
  expect(screen.getByRole("link", { name: "Открыть КД КБ1" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Чертёж жгута КБ1" }));
  expect(openDrawing).toHaveBeenLastCalledWith("КБ1");
  fireEvent.click(screen.getByRole("button", { name: "Открыть КД КБ2" }));
  expect(openDrawing).toHaveBeenLastCalledWith("КБ2");
  expect(screen.queryByRole("button", { name: "Чертёж жгута КБ2" })).toBeNull();
  // Отвязанный чертёж — не КД: открывать нечего, а вернуть его можно из окна.
  expect(screen.queryByRole("button", { name: "Открыть КД КБ3" })).toBeNull();
  expect(screen.getByRole("button", { name: /КД КБ3: 1\sфайл/ })).toBeInTheDocument();
});

it("an excluded КБ and a reader open the КД but cannot add to it", () => {
  const off = { who: "A", at: "2026-12-01T10:00:00", reason: "x" };
  const { unmount } = show([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"]), excluded: off }), assembly("КБ2")]);
  expect(screen.getByRole("link", { name: "Открыть КД КБ1" })).toHaveAttribute("href", URL_KD);
  expect(screen.queryByRole("button", { name: "Добавить файл КД КБ1" })).toBeNull();
  action("КБ1", "Открыть КД");
  expect(screen.getAllByRole("menuitem").map((item) => item.textContent?.replace(/\s/g, " "))).toEqual(["Открыть КД", "Файлы КД: 1 файл…", "Вернуть в заказ…"]);
  unmount();
  look([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"]) })]);
  expect(screen.getByRole("link", { name: "Открыть КД КБ1" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Добавить/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 1\sфайл/ }));
  expect(within(screen.getByRole("dialog", { name: "КД КБ1" })).getByRole("link", { name: "Открыть КД КБ1" })).toBeInTheDocument();
});

it("the window names only what will certainly stay out of the one file, and why", async () => {
  const files = vi.spyOn(kitsetsApi, "kdFiles").mockResolvedValue({ files: [{ id: "d0", reason: "" }, { id: "d1", reason: "формат STEP не переводится в страницы" }] });
  const { unmount } = show([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"], ["КБ1 — модель.step"]) })]);
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 2\sфайла/ }));
  expect(await screen.findByRole("columnheader", { name: "Не войдёт в общий файл" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "формат STEP не переводится в страницы" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "СБ.pdf" }).closest("tr")!.querySelector(".kd-left-out")).toBeEmptyDOMElement();
  expect(screen.getByRole("link", { name: "модель.step" })).toHaveAttribute("href", expect.stringContaining("/documents/d1"));
  unmount();
  files.mockResolvedValue({ files: [{ id: "d0", reason: "" }] });
  show([assembly("КБ1", { kd: kd(["КБ1 — СБ.pdf"]) })]);
  fireEvent.click(screen.getByRole("button", { name: /КД КБ1: 1\sфайл/ }));
  await act(async () => undefined);
  expect(screen.queryByRole("columnheader", { name: "Не войдёт в общий файл" })).toBeNull();
});

it("no answer about the one file (an older server) leaves the window as it was; a late answer never lands on another list", async () => {
  type Answer = Awaited<ReturnType<typeof kitsetsApi.kdFiles>>;
  const waiting: Array<{ done: (value: Answer) => void; fail: (reason: Error) => void }> = [];
  vi.spyOn(kitsetsApi, "kdFiles").mockImplementation(() => new Promise<Answer>((done, fail) => { waiting.push({ done, fail }); }));
  const props = { project: "713К.4", canEdit: false, close: vi.fn(), openDrawing: vi.fn(), addFile: vi.fn(), unlinkHarness: vi.fn(), restoreHarness: vi.fn(), removeUnlinked: vi.fn(), detach: vi.fn() };
  const { rerender } = render(<KdFilesWindow {...props} assembly={assembly("КБ1", { kd: kd(["КБ1 — a.pdf"]) })} />);
  rerender(<KdFilesWindow {...props} assembly={assembly("КБ1", { kd: kd(["КБ1 — a.pdf"], ["КБ1 — b.dwg"]) })} />);
  await waitFor(() => expect(waiting).toHaveLength(2));
  await act(async () => waiting[0].done({ files: [{ id: "d0", reason: "поздний ответ" }] }));
  expect(screen.queryByText("поздний ответ")).toBeNull();
  await act(async () => waiting[1].fail(new Error("404")));
  expect(screen.queryByRole("columnheader", { name: "Не войдёт в общий файл" })).toBeNull();
  expect(screen.getByRole("link", { name: "b.dwg" })).toBeInTheDocument();
});
