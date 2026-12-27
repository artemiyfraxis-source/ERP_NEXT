import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { hasUnsaved } from "./EditSection";
import { ReferencesPage, mapKey, repeatedMapKeys, yesNoChoices } from "./ReferencesPage";
import type { Principal } from "./api";
import { fieldTitle } from "./referenceLabels";
import { blockLines } from "./test/blocks";
import { dbTab } from "./test/dbTabs";

/* «База данных», обход 21.12.2026 (L05): несохранённые карты, повтор ключа, обязательные поля и да/нет в окне записи,
   честные числа вкладок и отказ загрузки, серии разъёмов только с правом шаблонов. */

const admin: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "admin@example.test", name: "Администратор", department: "ERP" },
  roles: ["admin"], access_level: "admin", permissions: { erpref: "edit", procurement: "edit" },
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

function typeInCell(cell: HTMLElement, value: string) {
  fireEvent.click(cell);
  fireEvent.keyDown(cell, { key: "Enter" });
  const input = within(cell).getByRole("textbox");
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
}

const terColumns = ["Product Name", "Series", "Артикул контакта (REEL)", "Артикул контакта (BAG)", "ОТР", "С зачисткой"];
const terRecord = { id: "t1", tab: "ter", display_text: "DS1066", source_sheet: "БД.ТЕР", fields: {
  "Product Name": "DS1066", Series: "I-DS1066", "Артикул контакта (REEL)": "T-DS1066-SC600", "Артикул контакта (BAG)": "", ОТР: "TRUE", "С зачисткой": "да" } };

it("REF-02: an unsaved map row asks before leaving; REF-16: a repeated key is marked and waits for the save", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [{ key: "chipdip.ru", value: "ЧипДип" }], countries: [], gost_awg: [], can_edit: { suppliers: true } });
    if (path === "/api/references/bases") return json({ bases: [] });
    return json({ metadata: null, records: [] });
  });
  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  await screen.findByText("ЧипДип", { selector: "td" });
  expect(hasUnsaved()).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
  const rows = screen.getAllByRole("row");
  const blank = rows[rows.length - 1];
  typeInCell(within(blank).getAllByRole("cell")[0], "https://www.chipdip.ru/catalog");
  await waitFor(() => expect(hasUnsaved()).toBe(true));
  expect(await screen.findByRole("alert")).toHaveTextContent("Ключ повторяется: «chipdip.ru»");
  expect(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ })).toBeDisabled();
  expect(document.querySelectorAll(".rf-row-repeated")).toHaveLength(2);
});

it("a stored yes/no spelling is the option of its answer", () => {
  expect(yesNoChoices("TRUE").map((choice) => choice.value)).toEqual(["", "TRUE", "FALSE"]);
  expect(yesNoChoices("да").map((choice) => choice.value)).toEqual(["", "да", "FALSE"]);
  expect(yesNoChoices("Нет").map((choice) => choice.value)).toEqual(["", "TRUE", "Нет"]);
  expect(yesNoChoices("maybe")).toHaveLength(3); // the window keeps an unknown value selectable on its own
});

it("map keys compare as the server does", () => {
  expect(mapKey("suppliers", "HTTPS://www.Chipdip.ru/path?x")).toBe("chipdip.ru");
  expect(mapKey("suppliers", "Склад")).toBe("склад");
  expect(mapKey("countries", "  Fraxis   ООО ")).toBe("fraxis ооо");
  expect([...repeatedMapKeys("countries", [{ key: "КВТ", value: "Россия" }, { key: "квт ", value: "Китай" }, { key: "", value: "" }])]).toEqual([[0, "КВТ"], [1, "КВТ"]]);
});

it("REF-05 / REF-15: a new contact needs «Серия» and the reel OR the bag article; yes/no cells are choices", async () => {
  const posted: Array<Record<string, string>> = [];
  const patched: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations" && init?.method === "POST") { posted.push(JSON.parse(String(init.body)).fields); return json(terRecord); }
    if (path.startsWith("/api/references/tech-operations/") && init?.method === "PATCH") { patched.push(JSON.parse(String(init.body))); return json(terRecord); }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, records: [terRecord] });
    return json({}, 404);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Запись" }));
  const form = await screen.findByRole("form", { name: /^Новая запись/ });
  expect(within(form).getByText(/^\* — обязательно; нужен артикул катушки или пакета/)).toBeInTheDocument();
  const starred = Array.from(form.querySelectorAll(".rw-required")).map((star) => star.closest("label")?.textContent?.replace("\u00a0*", ""));
  expect(starred).toEqual(["Серия", "Артикул контакта (катушка)", "Артикул контакта (пакет)"]);

  fireEvent.change(within(form).getByLabelText(/^Наименование/), { target: { value: "DS1067" } });
  fireEvent.click(within(form).getByRole("button", { name: "Сохранить запись" }));
  expect(await within(form).findAllByText("Нужен артикул катушки или пакета — хватит одного")).toHaveLength(2);
  expect(within(form).getByText("Обязательное поле: по нему запись ищут и узнают.")).toBeInTheDocument();
  expect(posted).toEqual([]);

  fireEvent.change(within(form).getByLabelText(/^Серия/), { target: { value: "I-DS1067" } });
  fireEvent.change(within(form).getByLabelText(/^Артикул контакта \(пакет\)/), { target: { value: "T-DS1067-B" } });
  const otr = within(form).getByLabelText(/^ОТР/) as HTMLSelectElement;
  expect(otr.tagName).toBe("SELECT");
  fireEvent.change(otr, { target: { value: "TRUE" } });
  fireEvent.click(within(form).getByRole("button", { name: "Сохранить запись" }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(posted[0]).toMatchObject({ Series: "I-DS1067", "Артикул контакта (BAG)": "T-DS1067-B", ОТР: "TRUE" });

  // an existing row: «да» typed on the sheet stays selectable as it is, a choice stores TRUE / FALSE
  fireEvent.click(await screen.findByText("T-DS1066-SC600"));
  const strip = await screen.findByLabelText(/^С зачисткой/) as HTMLSelectElement;
  // the legacy «да» is the «да» option itself: one «да», selected, nothing written by opening the window
  expect(Array.from(strip.options).map((option) => option.textContent)).toEqual(["—", "да", "нет"]);
  expect(strip.selectedOptions[0].textContent).toBe("да");
  fireEvent.change(strip, { target: { value: "FALSE" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  await waitFor(() => expect(patched).toEqual([{ edits: [{ field: "С зачисткой", old: "да", value: "FALSE" }] }]));
});

it("REF-01: the server's refusal lands under the field it names", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations/") && init?.method === "PATCH") return json({ detail:
      "Высота обжима проводника, мм: укажите число больше нуля, диапазон «0,70–0,75», допуск «1,17 ± 0,05» или по сечениям «24 AWG: 0,70–0,75» (сечение — строкой) или оставьте пустым, а не «abc»" }, 422);
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: [...terColumns, "Высота обжима проводника , мм"],
      records: [{ ...terRecord, fields: { ...terRecord.fields, "Высота обжима проводника , мм": "" } }] });
    return json({}, 404);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1066-SC600"));
  const height = await screen.findByLabelText(/^Высота обжима проводника/);
  fireEvent.change(height, { target: { value: "abc" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  expect(await screen.findByText(/^укажите число больше нуля/)).toHaveAttribute("id", `${height.id}-error`);
});

it("REF-08: a list that did not come is an error with «Повторить», its tab has no number; REF-22: no series without the right", async () => {
  let fail = true;
  const requests: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input); requests.push(path);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [], tabs: { lug: 112 } });
    if (path.includes("tab=lug")) return fail ? json({ detail: "boom" }, 500) : json({ metadata: null, columns: terColumns, records: [{ ...terRecord, id: "l1", tab: "lug" }] });
    if (path.startsWith("/api/techcards/connector-series")) return json({ series: [] });
    return json({ metadata: null, records: [] });
  });
  render(<ReferencesPage principal={admin} initialTab="lug" />);
  const failed = await screen.findByText(/Не удалось загрузить «Наконечники»/);
  expect(screen.queryByText("Записей нет.")).toBeNull();
  await waitFor(() => expect(dbTab("Наконечники").textContent).toBe("Наконечники"));
  fail = false;
  fireEvent.click(within(failed.closest(".rf-load-failed") as HTMLElement).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("T-DS1066-SC600")).toBeInTheDocument();
  expect(dbTab("Наконечники")).toHaveTextContent(/1$/);
  expect(requests.some((path) => path.includes("connector-series"))).toBe(false);
});

it("REF-W20: the contacts stand in the server's groups and order; an answer without them (an older API) — by the «Серия» cell", async () => {
  const requests: string[] = [];
  let rows = [{ ...terRecord, group: "JST первая", group_order: 1 }, { ...terRecord, id: "t2", group: "TE вторая", group_order: 0, fields: { ...terRecord.fields, "Артикул контакта (REEL)": "ZZ-9" } }];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input); requests.push(path);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/techcards/connector-series")) return json({ series: [] });
    if (path.startsWith("/api/techcards/")) return json({ items: [], series_count: 0 });
    if (path.startsWith("/api/references/tech-operations?") && path.includes("tab=ter")) return json({ metadata: null, columns: terColumns, records: rows });
    return json({ metadata: null, records: [] });
  });
  const first = render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("T-DS1066-SC600");
  expect(blockLines()).toEqual(["TE вторая серия I-DS1066 · 1", "JST первая серия I-DS1066 · 1"]);
  first.unmount();
  rows = rows.map(({ group: _group, group_order: _order, ...row }) => row as (typeof rows)[number]);
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  await screen.findByText("T-DS1066-SC600");
  expect(blockLines()).toHaveLength(1);
  expect(requests.some((path) => path.includes("connector-series"))).toBe(false);
});

it("REF-06 / REF-07: an equipment chip waits for the models; «Коаксиальные кабели» counts the list's rows", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [], tabs: { ob: 130, cab_coax: 31 }, cables: { coax: 53, wire: 0, multi: 0, lan: 0 } });
    if (/[?&]tab=ob(&|$)/.test(path)) return new Promise<Response>(() => undefined); // the equipment family never comes
    return json({ metadata: null, records: [] });
  });
  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  await waitFor(() => expect(dbTab("Коаксиальные кабели")).toHaveTextContent(/53$/));
  expect(dbTab("Оборудование операционное").textContent).toBe("Оборудование операционное");
});

it("REF-20: the ОБ card's power reads «Потребление, Вт»", () => {
  expect(fieldTitle("Потребление,вват/ч")).toBe("Потребление, Вт");
});
