import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { MachineCommand, MachineControl } from "./machineControlApi";
import { Ob019Correction, correctionPreview } from "./Ob019Correction";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const OFFSETS = (["length_mm", "strip_front_mm", "strip_back_mm", "diameter_mm"] as const).map((key) => ({
  key, label: { length_mm: "Длина провода", strip_front_mm: "Зачистка начала", strip_back_mm: "Зачистка конца", diameter_mm: "Диаметр провода" }[key],
  offset: "0,00", reason: "", updated_by: "", updated_at: null, etk: key.startsWith("strip"),
}));
const CONTROL: MachineControl = { problem: "", state: 102, commands: [], offsets: OFFSETS, can_edit: true,
  length_correction: { value: "0,40", register: "D54", legacy_offset: "0,00" } };
const MACHINE = { length_mm: 300, strip_front_mm: 5, strip_back_mm: 5, pull_front_mm: 7, pull_back_mm: 0, diameter_mm: 0.8, knife_back_mm: 0.1 };
const CHANGED = "Поправка длины на станке изменилась после пробы — отрежьте 1 шт, перемерьте и введите новый замер";
const LENGTH_COMMAND: MachineCommand = { id: "length-1", status: "queued", status_text: "Ждёт агента станка", tone: "info",
  purpose: "settings", summary: "Поправка длины", fields: [], error: "", created_by: "Оператор Тест", created_at: "2026-11-23T10:00:00+03:00", finished_at: null };

function server(answer: unknown, status = 200) {
  const posts: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    posts.push({ url: decodeURIComponent(String(input)), body: JSON.parse(String(init?.body)) });
    return json(answer, status);
  });
  return posts;
}

const trial = (label: string) => screen.getByLabelText(`${label}: получилось, мм`);
const SAVE = { name: /^Записать поправку/ };
afterEach(() => { vi.restoreAllMocks(); });

it("words the correction the server will make from the machine value", () => {
  expect(correctionPreview(325, 320, 325)).toBe("На станке 325,00, получилось 320,00 → поправка +5,00 мм, следующая запись 330,00");
  expect(correctionPreview(5, 5.4, null)).toBe("На станке 5,00, получилось 5,40 → поправка -0,40 мм");
});

it("shows three rows with the machine value and words what will happen for each measurement", () => {
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  const table = screen.getByRole("table", { name: "Проба" });
  expect(within(table).getAllByRole("rowheader").map((cell) => cell.textContent)).toEqual(["Длина", "Зачистка начала", "Зачистка конца"]);
  expect(within(table).getByText("300,00 мм")).toBeInTheDocument();
  expect(screen.getByText("поправка длины станка сейчас +0,40 мм")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Записать поправку" })).toBeDisabled();
  fireEvent.change(trial("Длина"), { target: { value: "298,5" } });
  expect(screen.getByText(/Станок сам пересчитает поправку длины/)).toHaveTextContent("(сейчас +0,40 мм); длина задания 300,00 мм остаётся");
  fireEvent.change(trial("Зачистка начала"), { target: { value: "4,6" } });
  expect(screen.getByText("На станке 5,00, получилось 4,60 → поправка +0,40 мм, следующая запись 5,40")).toBeInTheDocument();
  fireEvent.change(trial("Зачистка конца"), { target: { value: "5" } });
  expect(screen.getByText("совпадает — без поправки")).toBeInTheDocument();
  // The matching row is not sent: «· 2».
  expect(screen.getByRole("button", { name: "Записать поправку · 2" })).toBeEnabled();
});

it("sends every measured row in one batch, strips before length, with the machine value each preview showed", async () => {
  const posts = server({ items: [{ offset: "0,40", etk: [], written: "5,00", measured: "4,60" },
    { offset: null, etk: [], written: "300,00", measured: "298,5", command: LENGTH_COMMAND }] });
  const saved = vi.fn(async () => "Зачистка начала 5,40 мм ждёт записи в станок");
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={saved} />);
  // Entered length first, strip second: the batch still lists the strip first.
  fireEvent.change(trial("Длина"), { target: { value: "298,5" } });
  fireEvent.change(trial("Зачистка начала"), { target: { value: "4,6" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 2" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/corrections", body: { items: [
    { parameter: "strip_front_mm", case: "machine", measured: "4,6", seen: "5,00" },
    { parameter: "length_mm", case: "machine", measured: "298,5", seen: "300,00", seen_correction: "0,40" }] } });
  expect(await screen.findByText("Поправка длины: отправлено…")).toBeInTheDocument();
  expect(await screen.findByText(/Зачистка начала: поправка \+0,40 мм/)).toHaveTextContent("Зачистка начала 5,40 мм ждёт записи в станок");
  expect(saved).toHaveBeenCalledWith("strip_front_mm");
  expect(saved).toHaveBeenCalledWith("length_mm");
  // The strip's input is cleared; the length keeps its text while the machine owns the command.
  expect(trial("Зачистка начала")).toHaveValue("");
  expect(trial("Длина")).toHaveValue("298,5");
  expect(trial("Длина")).toBeDisabled();
  expect(screen.getByRole("button", { name: /^Записать поправку/ })).toBeDisabled();
});

it("shows the length correction read back from the machine and stays final when the journal forgets it", () => {
  const done: MachineCommand = { ...LENGTH_COMMAND, status: "done", length_correction_before: "0,00", length_correction_after: "-1,25",
    finished_at: "2026-11-23T10:00:05+03:00" };
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  expect(screen.queryByText(/Поправка длины:/)).toBeNull();
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, commands: [done], length_correction: { value: "-1,25", register: "D54", legacy_offset: "5,00" } }}
    plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  // Without a command of ours in this render the old correction is only the legacy hint.
  expect(screen.getByText("Длина провода: старая поправка ERP +5,00 мм — больше не применяется")).toBeInTheDocument();
  expect(screen.getByText("поправка длины станка сейчас -1,25 мм")).toBeInTheDocument();
});

it("a strip equal to the machine with a stored offset still goes: the offset returns to 0", async () => {
  const posts = server({ items: [{ offset: "0,00", etk: [], written: "5,40", measured: "5,40" }] });
  const control = { ...CONTROL, offsets: CONTROL.offsets.map((item) => item.key === "strip_front_mm" ? { ...item, offset: "0,40" } : item) };
  const plan = { group_id: "g1", number: "ГР-1", wire: "ПВАМ 0,35", length_mm: "300,00", quantity: 1, rows: [
    { key: "strip_front_mm", label: "Зачистка начала", unit: "мм", nominal: "5,00", source: "ЭТК", offset: "0,40", value: "5,40", live: "5,40" }],
    job: { total_set: 1, order_quantity: 1, order_number: "", product: "" }, missing: [], blocking: [] };
  render(<Ob019Correction inventory="ОБ.019" control={control} plan={plan} machine={{ ...MACHINE, strip_front_mm: 5.4 }} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Зачистка начала"), { target: { value: "5,4" } });
  expect(screen.getByText("совпадает; поправка станка +0,40 будет снята, следующая запись 5,00")).toBeInTheDocument();
  // The end strip equal with no stored offset: nothing to change, not sent.
  fireEvent.change(trial("Зачистка конца"), { target: { value: "5" } });
  expect(screen.getByText("совпадает — без поправки")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toEqual({ items: [{ parameter: "strip_front_mm", case: "machine", measured: "5,4", seen: "5,40" }] });
});

it("a length pulse done: the input is free again and the machine's new correction is read back; it stays final when the journal forgets it", async () => {
  server({ items: [{ offset: null, etk: [], written: "300,00", measured: "298,5", command: LENGTH_COMMAND }] });
  const saved = vi.fn(async () => "");
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={saved} />);
  fireEvent.change(trial("Длина"), { target: { value: "298,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  expect(await screen.findByText("Поправка длины: отправлено…")).toBeInTheDocument();
  expect(trial("Длина")).toBeDisabled();
  const done: MachineCommand = { ...LENGTH_COMMAND, status: "done", status_text: "Записано", length_correction_before: "0,40",
    length_correction_after: "-1,25", finished_at: "2026-11-23T10:00:05+03:00" };
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, commands: [done], length_correction: { value: "-1,25", register: "D54", legacy_offset: "0,00" } }}
    plan={null} machine={MACHINE} linkUp onSaved={saved} />);
  expect(screen.getByText(/Поправка длины: выполнено/)).toHaveTextContent("Поправка станка: -1,25 мм");
  expect(trial("Длина")).toHaveValue("");
  expect(trial("Длина")).toBeEnabled();
  // The bounded machine journal may omit the command after later writes: its known outcome stays final.
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, commands: [], length_correction: { value: "-1,25", register: "D54", legacy_offset: "0,00" } }}
    plan={null} machine={MACHINE} linkUp onSaved={saved} />);
  expect(screen.queryByText("Поправка длины: отправлено…")).toBeNull();
  expect(screen.getByText(/Поправка длины: выполнено/)).toBeInTheDocument();
  expect(trial("Длина")).toBeEnabled();
});

it("a length pulse refused by the machine keeps the measurement for the repeat", async () => {
  server({ items: [{ offset: null, etk: [], written: "300,00", measured: "298,5", command: LENGTH_COMMAND }] });
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "298,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await screen.findByText("Поправка длины: отправлено…");
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, commands: [{ ...LENGTH_COMMAND, status: "failed", status_text: "Отказ", error: "Станок не готов" }] }}
    plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  expect(screen.getByText("Поправка длины: отказ: Станок не готов")).toHaveClass("tone-danger");
  expect(trial("Длина")).toHaveValue("298,5");
  expect(trial("Длина")).toBeEnabled();
  expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled();
});

it("a length pulse with an unknown result spends the measurement: the same one sent again could correct twice", async () => {
  server({ items: [{ offset: null, etk: [], written: "300,00", measured: "298,5", command: LENGTH_COMMAND }] });
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "298,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await screen.findByText("Поправка длины: отправлено…");
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, commands: [{ ...LENGTH_COMMAND, status: "unknown", status_text: "Результат неизвестен" }] }}
    plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  expect(screen.getByText("Поправка длины: результат неизвестен — проверьте поправку станка, отрежьте 1 шт и перемерьте")).toHaveClass("tone-warn");
  expect(trial("Длина")).toHaveValue("");
  expect(screen.getByRole("button", { name: "Записать поправку" })).toBeDisabled();
});

it("measurements need a live machine: the row says so and nothing is sent", () => {
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp={false} onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "298" } });
  expect(screen.getAllByText("Нужна связь со станком: поправка считается от значения на станке").length).toBeGreaterThan(0);
  expect(screen.getByRole("button", { name: "Записать поправку" })).toBeDisabled();
});

it("a quiet reason replaces the table while the machine cuts", () => {
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} quiet="— когда станок стоит: отрежьте 1–3 шт" />);
  expect(screen.queryByRole("table", { name: "Проба" })).toBeNull();
  expect(screen.getByText("— когда станок стоит: отрежьте 1–3 шт")).toBeInTheDocument();
});

it("shows the server's refusal and keeps what was typed for the repeat", async () => {
  server({ detail: "Значение на станке изменилось после пробы — проверьте и повторите" }, 409);
  const saved = vi.fn(async () => "");
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={{ ...MACHINE, strip_front_mm: 5.4 }} linkUp onSaved={saved} />);
  fireEvent.change(trial("Зачистка начала"), { target: { value: "4,6" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  expect(await screen.findByText("Значение на станке изменилось после пробы — проверьте и повторите")).toHaveClass("tone-danger");
  expect(saved).not.toHaveBeenCalled();
  expect(trial("Зачистка начала")).toHaveValue("4,6");
});

it("«Размер в ЭТК неверный…» fixes the ETK size with the one-item route", async () => {
  const plan = { group_id: "g1", number: "ГР-1", wire: "ПВАМ 0,35", length_mm: "300,00", quantity: 1, rows: [
    { key: "strip_front_mm", label: "Зачистка начала", unit: "мм", nominal: "5,00", source: "ЭТК", offset: "0,00", value: "5,00", live: "5,00" }],
    job: { total_set: 1, order_quantity: 1, order_number: "", product: "" }, missing: [], blocking: [] };
  const posts = server({ offset: "0,00", etk: [{ card_id: "c1", project: "663К.2", revision: 4 }] });
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={plan} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.click(screen.getByRole("button", { name: "Размер в ЭТК неверный…" }));
  fireEvent.change(screen.getByLabelText("Верный размер ЭТК, мм"), { target: { value: "5,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Исправить ЭТК" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({ url: "/api/production/machines/card/ОБ.019/correction", body: { parameter: "strip_front_mm", case: "etk", etk_value: "5,5", group_id: "g1" } });
  expect(await screen.findByText(/ЭТК 663К.2, ревизия 4/)).toBeInTheDocument();
});

it("a length answer without a command still shows the strips that were already applied", async () => {
  server({ items: [{ offset: "0,40", etk: [], written: "5,00", measured: "4,60" }, { offset: null, etk: [], written: "300,00", measured: "298,5" }] });
  const saved = vi.fn(async () => "");
  render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={saved} />);
  fireEvent.change(trial("Длина"), { target: { value: "298,5" } });
  fireEvent.change(trial("Зачистка начала"), { target: { value: "4,6" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 2" }));
  expect(await screen.findByText(/Зачистка начала: поправка \+0,40 мм/)).toBeInTheDocument();
  expect(screen.getByText("Станок не подтвердил приём поправки — обновите карточку")).toHaveClass("tone-danger");
});

it("a repeat after a lost answer sends the D54 seen when the length was measured, not the one polled since", async () => {
  const posts: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    posts.push({ url: decodeURIComponent(String(input)), body: JSON.parse(String(init?.body)) });
    if (posts.length === 1) throw new TypeError("Failed to fetch");  // the answer is lost on the tablet's link
    return json({ detail: CHANGED }, 409);
  });
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "320" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled());
  expect(trial("Длина")).toHaveValue("320");
  // The pulse went through anyway: the next poll shows the PLC's new correction.
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, length_correction: { value: "5,40", register: "D54", legacy_offset: "0,00" } }}
    plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts.map((post) => (post.body as { items: { seen_correction?: string }[] }).items[0].seen_correction)).toEqual(["0,40", "0,40"]);
  // A new measurement over the new correction: cleared and typed again, it carries D54 as it is now.
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled());
  // The server refused (409): replacing the text in ONE edit, no empty value between, must recapture D54.
  fireEvent.change(trial("Длина"), { target: { value: "319,5" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(3));
  expect((posts[2].body as { items: { seen_correction?: string }[] }).items[0].seen_correction).toBe("5,40");
});

it("another refusal (a write already going from a second tablet) keeps the captured D54 for the next measurement", async () => {
  const posts: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    posts.push({ url: decodeURIComponent(String(input)), body: JSON.parse(String(init?.body)) });
    if (posts.length === 1) throw new TypeError("Failed to fetch");
    return json({ detail: "На станок уже идёт запись — дождитесь её результата" }, 409);
  });
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "320" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled());
  // The other tablet's pulse went through: the poll shows the corrected D54.
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, length_correction: { value: "5,40", register: "D54", legacy_offset: "0,00" } }}
    plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled());
  fireEvent.change(trial("Длина"), { target: { value: "319,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(3));
  // Not re-read: the server compares it with D54 now and refuses the repeat instead of correcting twice.
  expect(posts.map((post) => (post.body as { items: { seen_correction?: string }[] }).items[0].seen_correction)).toEqual(["0,40", "0,40", "0,40"]);
});

it("the same text after a «поправка длины изменилась» refusal is not a new measurement: D54 is not re-read", async () => {
  const posts: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    posts.push({ url: decodeURIComponent(String(input)), body: JSON.parse(String(init?.body)) });
    return json({ detail: CHANGED }, 409);
  });
  const { rerender } = render(<Ob019Correction inventory="ОБ.019" control={CONTROL} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "320" } });
  rerender(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, length_correction: { value: "5,40", register: "D54", legacy_offset: "0,00" } }}
    plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  await waitFor(() => expect(screen.getByRole("button", { name: "Записать поправку · 1" })).toBeEnabled());
  fireEvent.change(trial("Длина"), { target: { value: "320 " } });
  fireEvent.click(screen.getByRole("button", { name: "Записать поправку · 1" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts.map((post) => (post.body as { items: { seen_correction?: string }[] }).items[0].seen_correction)).toEqual(["0,40", "0,40"]);
});

it("no D54 from the machine: a length measurement is refused with the reason and nothing is sent", () => {
  const posts = server({});
  render(<Ob019Correction inventory="ОБ.019" control={{ ...CONTROL, length_correction: undefined }} plan={null} machine={MACHINE} linkUp onSaved={async () => ""} />);
  fireEvent.change(trial("Длина"), { target: { value: "298" } });
  expect(screen.getByText("Станок не прислал поправку длины — дождитесь данных")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Записать поправку/ })).toBeDisabled();
  expect(posts).toEqual([]);
});
