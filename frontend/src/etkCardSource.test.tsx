import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkPrintPages } from "./etkPrint";
import { etkCardSourceNote, etkCardsChangedNote, etkCardsNote, etkEditMoment } from "./etkCardSource";
import { changedLinesOnly } from "./EtkReturnToTemplate";
import { etkSheetFullMode } from "./test/etkFullMode";

// Эти тесты проверяют карточку операции «Полного по СТО»; «У станка» — EtkOperationStation.test.tsx.
etkSheetFullMode();

/* Владелец 17.10: карточка операции без правок идёт из базы (шаблона), а не копией; у операции видно, откуда она, а
   «Править операцию» может сохранить правку и в шаблон. */

function principal(permissions: Record<string, string>): Principal {
  return { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions } as Principal;
}

function card(source: string, changedAt = ""): ProjectTechcard {
  return { id: "t", version: 3, project: "614К.1", item_index: "КБ1", product_name: "Жгут", revision: 1, status: "Выдана",
    manual_operation_keys: [], document: {
      kit: { part_quantity: "10" },
      operations: [{
        position: 1, code: "CUT_WIRE", connector: "1", side: "", type: "cutWire", title: "Резка", template_id: "cut-wire",
        card_source: source, card_changed_at: changedAt,
        card: { name: "Резка", safety: "", defects: "", steps: [{ number: "1", kind: "Операция", text: "Отрезать провод", tolerance: "" }], tooling: [] },
        components: [], semis: [], result: [], time: [],
      }],
    } } as unknown as ProjectTechcard;
}

function mockFetch() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const body = String(input).includes("/operations/") && init?.method === "PUT" ? { ...card("template", "2026-10-17T12:00:00+02:00"), version: 4, revision: 2 } : { items: [] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}

afterEach(() => vi.restoreAllMocks());

it("names where the card comes from: the template with its date, a hand edit in this ETK, the copy of the build", () => {
  // «По шаблону» — состояние по умолчанию: служебной строки нет (ЭТК-VIS-1, 11.12).
  expect(etkCardSourceNote({ card_source: "template", card_changed_at: "2026-10-17T12:00:00+02:00" })).toBe("");
  expect(etkCardSourceNote({ card_source: "template", card_changed_at: "" })).toBe("");
  expect(etkCardSourceNote({ card_source: "edited", card_changed_at: "2026-10-17T09:30:00" })).toBe("правлена в ТК 17.10");
  expect(etkCardSourceNote({ card_source: "snapshot" })).toBe("копия на момент сборки");
  expect(etkCardSourceNote({})).toBe("");
});

it("shows the note under the operation title and prints the same line", () => {
  mockFetch();
  render(<EtkSheet card={card("template", "2026-10-17T12:00:00+02:00")} principal={principal({ techcards: "view" })} onChange={() => undefined} />);

  expect(screen.queryByText(/по шаблону/)).not.toBeInTheDocument();  // состояние по умолчанию — без служебной строки
  expect(screen.getByText("операция 1 из 1")).toHaveAttribute("title", "CUT_WIRE");
  const page = etkPrintPages(card("edited", "2026-10-16T08:00:00"), [], {}).find((item) => item.title.startsWith("Операция 1."));
  expect(page?.subtitle).toBe("правлена в ТК 16.10");
});

it("«Сохранить также в шаблон» asks first and sends the edit to the template too", async () => {
  const fetch = mockFetch();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const changed = vi.fn();
  render(<EtkSheet card={card("template")} principal={principal({ techcards: "edit", erptctpl: "edit" })} onChange={changed} />);

  fireEvent.click(screen.getByRole("button", { name: "Править операцию" }));
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  fireEvent.click(screen.getByRole("checkbox", { name: "Сохранить также в шаблон" }));
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить ревизию \d+ и шаблон$/ }));
  // the question is an ERP window, not the browser's confirm
  const ask = screen.getByRole("dialog", { name: "Подтверждение сохранения" });
  expect(within(ask).getByText(/все ЭТК с этой операцией/)).toBeInTheDocument();
  fireEvent.click(within(ask).getByRole("button", { name: /^Сохранить ревизию \d+ и шаблон$/ }));

  await waitFor(() => expect(changed).toHaveBeenCalled());
  expect(confirm).not.toHaveBeenCalled();
  const put = fetch.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(JSON.parse(String(put?.[1]?.body))).toMatchObject({ version: 3, to_template: true });
});

it("without the right to edit templates the checkbox is not offered; a plain edit stays in this ETK", async () => {
  const fetch = mockFetch();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const changed = vi.fn();
  render(<EtkSheet card={card("template")} principal={principal({ techcards: "edit" })} onChange={changed} />);

  fireEvent.click(screen.getByRole("button", { name: "Править операцию" }));
  expect(screen.queryByRole("checkbox", { name: "Сохранить также в шаблон" })).toBeNull();
  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Отрезать провод по КД" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить ревизию \d+$/ }));

  await waitFor(() => expect(changed).toHaveBeenCalled());
  expect(confirm).not.toHaveBeenCalled();
  const put = fetch.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(JSON.parse(String(put?.[1]?.body))).not.toHaveProperty("to_template");
});

/* «Мои задания» (владелец 17.10): у ПФ — откуда карточки его операций ЭТК, и не изменился ли шаблон после первого «Начать». */
const tpl = (position: number, at = "") => ({ position, source: "template", changed_at: at });

it("одна строка на операции ЭТК ПФ: даты шаблонов через запятую, правленные и копии отдельно", () => {
  expect(etkCardsNote([tpl(1, "2026-10-15T09:00:00"), tpl(2, "2026-10-15T11:00:00"), tpl(3, "2026-10-16T08:00:00")]))
    .toBe("по шаблону от 15.10, 16.10");
  expect(etkCardsNote([tpl(1), { position: 2, source: "edited", changed_at: "2026-10-16T14:30:00" }, { position: 3, source: "snapshot", changed_at: "" }]))
    .toBe("по шаблону · правлена в ТК 16.10 · копия на момент сборки");
  expect(etkCardsNote([])).toBe("");
});

it("правка без пояса — отметка прежнего сервера (UTC+3): день цеха, а не день старых часов", () => {
  // 22.12 00:30 прежнего сервера — 21.12 22:30 в цеху; летом разница час.
  for (const at of ["2026-12-22T00:30:00", "22.12.2026 00:30", "2026-12-21T22:30:00+01:00", "2026-12-21T21:30:00Z"]) {
    expect(etkEditMoment(at)?.toISOString(), at).toBe("2026-12-21T21:30:00.000Z");
    expect(etkCardSourceNote({ card_source: "edited", card_changed_at: at }), at).toBe("правлена в ТК 21.12");
    expect(etkCardsNote([{ position: 1, source: "edited", changed_at: at }]), at).toBe("правлена в ТК 21.12");
  }
  expect(etkCardSourceNote({ card_source: "edited", card_changed_at: "2026-07-02T00:30:00" })).toBe("правлена в ТК 01.07");
  expect(etkCardSourceNote({ card_source: "edited", card_changed_at: "2026-07-02T01:30:00" })).toBe("правлена в ТК 02.07");
  // Только дата — день как есть; не дата — пустого момента нет.
  expect(etkCardSourceNote({ card_source: "edited", card_changed_at: "2026-12-22" })).toBe("правлена в ТК 22.12");
  for (const none of ["", null, undefined, "17.12.2026", "вчера"]) expect(etkEditMoment(none)).toBeNull();
  // Момент шаблона — момент сервера: 23:30 UTC — уже следующий день цеха.
  expect(etkCardsNote([tpl(1, "2026-10-15T23:30:00Z")])).toBe("по шаблону от 16.10");
});

it("та же версия карточки, записанная с другим смещением, — не «изменена после начала»", () => {
  const started = [tpl(1, "2026-12-15T10:00:00Z"), { position: 2, source: "edited", changed_at: "2026-12-17T12:00:00" }];
  const live = [tpl(1, "2026-12-15T11:00:00+01:00"), { position: 2, source: "edited", changed_at: "2026-12-17T10:00:00+01:00" }];
  expect(etkCardsChangedNote({ live, started })).toBe("");
  expect(etkCardsChangedNote({ live: [tpl(1, "2026-12-15T11:01:00+01:00")], started })).toBe("шаблон изменён после начала");
});

it("шаблон, изменённый после начала, виден; не начинали или всё как было — пусто", () => {
  const started = [tpl(1, "2026-10-15T09:00:00"), tpl(2)];
  expect(etkCardsChangedNote({ live: started, started })).toBe("");
  expect(etkCardsChangedNote({ live: [tpl(1, "2026-10-17T15:20:00"), tpl(2)], started })).toBe("шаблон изменён после начала");
  expect(etkCardsChangedNote({ live: [tpl(1, "2026-10-15T09:00:00"), { position: 2, source: "edited", changed_at: "2026-10-17T10:00:00" }], started }))
    .toBe("правлена в ТК после начала");
  expect(etkCardsChangedNote({ live: [tpl(1, "2026-10-17T15:20:00")], started: null })).toBe("");
  // На начале ЭТК не было (записан пустой список) — сравнивать не с чем.
  expect(etkCardsChangedNote({ live: [tpl(1, "2026-10-17T15:20:00")], started: [] })).toBe("");
  expect(etkCardsChangedNote(undefined)).toBe("");
});

/* Правка, которой шаблон уже не примет (#1568, круг 7): причина вместо галочки и выход — «Вернуть операцию к шаблону». */
const KEY = "CUT_WIRE::1::";
const REASON = "Шаблон операции CUT_WIRE изменили после того, как по прежнему тексту заполнили и правили эту карту.";

function mockReturn(answer: (method: string) => Response) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => String(input).includes("/template-return/")
    ? answer(init?.method ?? "GET") : new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
}
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const editor = principal({ techcards: "edit", erptctpl: "edit" });

it("a hand edit the template cannot take: the reason stands in place of the tick; an answer without the field keeps the tick", () => {
  mockReturn(() => reply({}));
  const { unmount } = render(<EtkSheet card={{ ...card("edited"), template_refusals: { [KEY]: REASON } }} principal={editor} onChange={() => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Править операцию" }));
  expect(screen.queryByRole("checkbox", { name: "Сохранить также в шаблон" })).toBeNull();
  expect(screen.getByRole("note")).toHaveTextContent(`В шаблон не сохранить. ${REASON}`);
  unmount();
  render(<EtkSheet card={card("edited")} principal={editor} onChange={() => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Править операцию" }));
  expect(screen.getByRole("checkbox", { name: "Сохранить также в шаблон" })).toBeInTheDocument();
});

it("«Вернуть операцию к шаблону» names the text that goes and writes only after the confirmation", async () => {
  const fetch = mockReturn((method) => method === "POST" ? reply({ ...card("template"), version: 4, revision: 2 })
    : reply({ seen: "abc", changes: [{ operation_key: KEY, label: "Операция 1", field: "Шаг 1", old: "Отрезать по месту", new: "Отрезать провод" }] }));
  const changed = vi.fn();
  render(<EtkSheet card={card("edited")} principal={editor} onChange={changed} />);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть операцию к шаблону" }));
  const ask = await screen.findByRole("dialog", { name: "Вернуть операцию к шаблону" });
  expect(await within(ask).findByText("Отрезать по месту")).toBeInTheDocument();
  expect(within(ask).getByText(/Ручная правка операции 1 «Резка» в этой ЭТК пропадёт.*ревизия 2/)).toBeInTheDocument();
  fireEvent.click(within(ask).getByRole("button", { name: "Отмена" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(fetch.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "Вернуть операцию к шаблону" }));
  const again = await screen.findByRole("dialog", { name: "Вернуть операцию к шаблону" });
  await within(again).findByText("Отрезать по месту");
  fireEvent.click(within(again).getByRole("button", { name: "Вернуть операцию к шаблону" }));
  await waitFor(() => expect(changed).toHaveBeenCalledWith(expect.objectContaining({ version: 4 })));
  const post = fetch.mock.calls.find(([, init]) => init?.method === "POST");
  expect(String(post?.[0])).toContain(`/api/techcards/projects/t/template-return/${encodeURIComponent(KEY)}`);
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({ version: 3, seen: "abc" });
  expect(await screen.findByText("Операция возвращена к шаблону · ревизия 2")).toBeInTheDocument();
});

it("the template changed under the open window: the refusal stays and the list is read again", async () => {
  let read = 0;
  mockReturn((method) => method === "POST" ? reply({ detail: "Шаблон операции изменился — посмотрите ещё раз" }, 422)
    : reply({ seen: `s${++read}`, changes: [{ operation_key: KEY, label: "", field: "Шаг 1", old: "Было", new: `Станет ${read}` }] }));
  const changed = vi.fn();
  render(<EtkSheet card={card("edited")} principal={editor} onChange={changed} />);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть операцию к шаблону" }));
  const ask = await screen.findByRole("dialog", { name: "Вернуть операцию к шаблону" });
  await within(ask).findByText("Станет 1");
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуть операцию к шаблону" }));
  expect(await within(ask).findByText("Станет 2")).toBeInTheDocument();
  expect(within(ask).getByRole("alert")).toHaveTextContent("посмотрите ещё раз");
  expect(changed).not.toHaveBeenCalled();
});

it("of a long text only the lines that differ are listed", () => {
  const item = { operation_key: KEY, label: "", field: "Требование безопасности" };
  expect(changedLinesOnly({ ...item, old: "Очки надеть.\nПерчатки надеть.", new: "Очки надеть." })).toEqual({ ...item, old: "Перчатки надеть.", new: "" });
  expect(changedLinesOnly({ ...item, old: "Одна", new: "Другая" })).toEqual({ ...item, old: "Одна", new: "Другая" });
  expect(changedLinesOnly({ ...item, old: "А\nБ", new: "Б\nА" })).toEqual({ ...item, old: "А\nБ", new: "Б\nА" });  // only the order
  expect(changedLinesOnly({ ...item, old: ["Линейка"], new: [] })).toEqual({ ...item, old: ["Линейка"], new: [] });
});

it("a refusal of the way back is said in the window, nothing is confirmed over it", async () => {
  mockReturn(() => reply({ detail: "вернуть её к шаблону нельзя" }, 422));
  render(<EtkSheet card={card("edited")} principal={editor} onChange={() => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Вернуть операцию к шаблону" }));
  const ask = await screen.findByRole("dialog", { name: "Вернуть операцию к шаблону" });
  expect(await within(ask).findByRole("alert")).toHaveTextContent("вернуть её к шаблону нельзя");
  expect(within(ask).getByRole("button", { name: "Вернуть операцию к шаблону" })).toBeDisabled();
});

it("the way back is offered only for a hand-edited operation and only to who edits techcards", () => {
  mockReturn(() => reply({}));
  const { unmount } = render(<EtkSheet card={card("template")} principal={editor} onChange={() => undefined} />);
  expect(screen.queryByRole("button", { name: "Вернуть операцию к шаблону" })).toBeNull();
  unmount();
  render(<EtkSheet card={card("edited")} principal={principal({ techcards: "view" })} onChange={() => undefined} />);
  expect(screen.queryByRole("button", { name: "Вернуть операцию к шаблону" })).toBeNull();
});
