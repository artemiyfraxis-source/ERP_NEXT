import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { acceptLabel, QcBatchAcceptWindow } from "./QcBatchAcceptWindow";
import { qualityApi, type QcBatchAcceptCard } from "./qualityApi";

const defects = [
  { code: "5.8.1", name: "КСВН вне нормы", class: "Критический", action: "Переделать", decision: "rework", quick: true },
  { code: "5.2.3", name: "Порез диэлектрика", class: "Значительный", action: "Брак, изолятор", decision: "reject", quick: true },
  { code: "5.9.9", name: "Редкий дефект", class: "Значительный", action: "Переделать", decision: "rework", quick: false },
] as QcBatchAcceptCard["defects"];

function makeCard(extra: Partial<QcBatchAcceptCard> = {}): QcBatchAcceptCard {
  return {
    task: { id: "t4", number: "ПЗ-0412", version: 7, project: "831К.", kb: "КБ4", name: "Кабельная сборка SMA" },
    control_text: "КСВН ≤ 1,70 — 1 из 10", not_handed: 0, columns: [{ key: "vswr", title: "КСВН" }],
    items: [
      { serial_id: "s1", number: "FRX.831К.КБ4.1", position: 1, handed_at: "2026-12-05T12:25:00+01:00", values: { vswr: { text: "1,41", bad: false } }, blocked: null, suggest: null, missing: [] },
      { serial_id: "s2", number: "FRX.831К.КБ4.2", position: 2, handed_at: "2026-12-05T12:30:00+01:00", values: {}, blocked: null, suggest: null, missing: [] },
      { serial_id: "s3", number: "FRX.831К.КБ4.3", position: 3, handed_at: "2026-12-05T12:35:00+01:00", values: { vswr: { text: "1,82", bad: true } },
        blocked: "последний замер КСВН негоден", suggest: { code: "5.8.1", location: "1,82 при 5 940 МГц > 1,70" }, missing: [] },
    ],
    defects, ...extra,
  };
}

const show = (card = makeCard()) => {
  vi.spyOn(qualityApi, "getBatchAccept").mockResolvedValue(card);
  const close = vi.fn(); const onAccepted = vi.fn();
  render(<QcBatchAcceptWindow taskId="t4" close={close} onAccepted={onAccepted} />);
  return { close, onAccepted };
};

afterEach(() => { vi.restoreAllMocks(); });

it("pre-sifts a blocked item with the suggested defect and location and keeps it from being un-sifted", async () => {
  show();
  const box = await screen.findByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.3" });
  expect(box).toBeChecked();
  expect(box).toBeDisabled();
  expect(box).toHaveAttribute("title", "последний замер КСВН негоден");
  const row = screen.getByRole("row", { name: /FRX\.831К\.КБ4\.3/ });
  expect(row).toHaveTextContent("5.8.1 КСВН вне нормы");
  expect(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.3")).toHaveValue("1,82 при 5 940 МГц > 1,70");
  expect(within(row).getByText("1,82").closest("td")).toHaveClass("tone-danger");
  expect(within(screen.getByRole("row", { name: /КБ4\.2/ })).getByText("—")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Принять 2 шт · доработка 1 · брак 0" })).toBeEnabled();
});

it("sifts by scan, reports an unknown number and requires a location before the submit is enabled", async () => {
  show();
  const scan = await screen.findByLabelText("Номер изделия для отсева");
  // Фокус ставит эффект после загрузки партии — ждём его, а не полагаемся на порядок рендера (флак в CI).
  await waitFor(() => expect(scan).toHaveFocus());
  fireEvent.change(scan, { target: { value: "FRX.831К.КБ4.9" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(await screen.findByText("Нет среди сданных в ОТК: FRX.831К.КБ4.9")).toBeInTheDocument();
  fireEvent.change(scan, { target: { value: "frx.831к.кб4.2" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.2" })).toBeChecked();
  expect(screen.getByText("у FRX.831К.КБ4.2 не выбран дефект")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /5\.2\.3/ }));
  expect(screen.getByRole("button", { name: "Брак", pressed: true })).toBeInTheDocument();
  expect(screen.getByText("у FRX.831К.КБ4.2 не указано, где дефект")).toBeInTheDocument();
  const submit = screen.getByRole("button", { name: /^Принять 1 шт ·/ });
  expect(submit).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.2"), { target: { value: "конец Б" } });
  expect(submit).toBeEnabled();
});

it("posts the sifted payload with the task version and shows the done state", async () => {
  const { onAccepted } = show();
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 1, rework: 1, rejected: 1, unmeasured: 0, defect_numbers: ["Б-12"], passport: "printed" });
  fireEvent.click(await screen.findByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.2" }));
  fireEvent.click(screen.getByRole("button", { name: /5\.2\.3/ }));
  fireEvent.change(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.2"), { target: { value: "конец Б" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 шт · доработка 1 · брак 1" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post).toHaveBeenCalledWith("t4", 7, [
    { serial_id: "s2", decision: "reject", defects: [{ code: "5.2.3", location: "конец Б" }] },
    { serial_id: "s3", decision: "rework", defects: [{ code: "5.8.1", location: "1,82 при 5 940 МГц > 1,70" }] },
  ], ["s1", "s2", "s3"]);
  expect(await screen.findByText(/Партия принята \d\d\.\d\d \d\d:\d\d/)).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Брак: 1 шт. · Б-12");
  expect(screen.getByRole("status")).toHaveTextContent("Паспорт на партию отправлен на принтер ОТК");
  expect(onAccepted).toHaveBeenCalled();
});

it("accepts the whole batch when nothing is sifted and sends a free-text defect with a null code", async () => {
  show(makeCard({ items: makeCard().items.slice(0, 2) }));
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 1, rework: 1, rejected: 0, unmeasured: 0, defect_numbers: [], passport: "" });
  expect(await screen.findByRole("button", { name: "Принять 2 шт" })).toBeEnabled();
  fireEvent.click(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.1" }));
  fireEvent.click(screen.getByRole("button", { name: "Другая причина…" }));
  fireEvent.change(screen.getByLabelText("Своя причина дефекта"), { target: { value: "Нет заглушки" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
  fireEvent.change(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.1"), { target: { value: "на конце А" } });
  fireEvent.click(screen.getByRole("button", { name: /^Принять 1 шт ·/ }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("t4", 7, [{ serial_id: "s1", decision: "rework", defects: [{ code: null, name: "Нет заглушки", location: "на конце А" }] }], expect.any(Array)));
});

it("tells the inspector to reload on a 409", async () => {
  show(makeCard({ items: makeCard().items.slice(0, 2) }));
  vi.spyOn(qualityApi, "postBatchAccept").mockRejectedValue(new ApiError("Задание изменилось — обновите окно (v8)", 409));
  fireEvent.click(await screen.findByRole("button", { name: "Принять 2 шт" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Задание изменилось — обновите окно (v8)");
  const load = vi.mocked(qualityApi.getBatchAccept);
  fireEvent.click(screen.getByRole("button", { name: "Обновить окно" }));
  await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
});

it("keeps the window and the sift on a rule refusal and blocks it only on a version conflict", async () => {
  show();
  const message = "Принять партию нельзя — ЭТК требует замер КСВН: нет годного замера КСВН у 1 шт.: FRX.831К.КБ4.2";
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockRejectedValueOnce(
    new ApiError(message, 409, { code: "rule", message }));
  const submit = await screen.findByRole("button", { name: "Принять 2 шт · доработка 1 · брак 0" });
  fireEvent.click(submit);
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.queryByRole("button", { name: "Обновить окно" })).not.toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.3" })).toBeChecked();
  expect(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.3")).toHaveValue("1,82 при 5 940 МГц > 1,70");
  await waitFor(() => expect(submit).toBeEnabled());
  post.mockRejectedValueOnce(new ApiError("Задание изменилось — обновите окно", 409,
    { code: "version", message: "Задание изменилось — обновите окно" }));
  fireEvent.click(submit);
  expect(await screen.findByRole("button", { name: "Обновить окно" })).toBeInTheDocument();
  expect(submit).toBeDisabled();
});

it("notes items the shop has not handed in yet", async () => {
  show(makeCard({ not_handed: 3 }));
  expect(await screen.findByText(/ещё не сданы цехом/)).toHaveTextContent("ещё не сданы цехом: 3 шт.");
});

it("finds an item scanned in the English layout (Latin lookalikes of Cyrillic letters)", async () => {
  show();
  const scan = await screen.findByLabelText("Номер изделия для отсева");
  fireEvent.change(scan, { target: { value: "FRX.831K.KB4.2" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.2" })).toBeChecked();
  expect(screen.queryByText(/Нет среди сданных/)).not.toBeInTheDocument();
});

it("makes a blocked row without a suggestion active from the keyboard and drops a suggest code missing from the catalogue", async () => {
  const card = makeCard();
  card.items[2] = { ...card.items[2], suggest: { code: "9.9.9", location: "место из замера" } };
  show(card);
  const row = await screen.findByRole("row", { name: "Изделие FRX.831К.КБ4.3" });
  expect(row).toHaveAttribute("tabindex", "0");
  expect(row).not.toHaveTextContent("9.9.9");
  expect(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.3")).toHaveValue("место из замера");
  expect(screen.getByText("у FRX.831К.КБ4.3 не выбран дефект")).toBeInTheDocument();
  fireEvent.keyDown(row, { key: "Enter" });
  expect(screen.getByLabelText("Дефекты FRX.831К.КБ4.3", { selector: "div" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /5\.2\.3/ }));
  expect(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.3")).toHaveValue("место из замера");
  expect(screen.queryByText(/не выбран дефект/)).not.toBeInTheDocument();
});

it("refuses up front when the ETK needs a VSWR measurement that is missing, until those items are sifted", async () => {
  const card = makeCard();
  const gap = "нет годного замера КСВН";
  card.items = [card.items[0], ...[2, 4, 11].map((position) => ({ ...card.items[1], serial_id: `m${position}`, number: `FRX.831К.КБ4.${position}`, position,
    missing: ["vswr"], vswr_gap: gap })), card.items[2]];
  show(card);
  // Обход 21.12 Q1: не «Принять можно», а красный отказ — тот же, что дал бы сервер (409), и кнопка недоступна.
  const refusal = await screen.findByText(/Без годного замера КСВН принять нельзя/);
  expect(refusal).toHaveTextContent("Без годного замера КСВН принять нельзя: FRX.831К.КБ4.2, .4, .11 — измерьте или отсейте.");
  expect(screen.queryByText(/Принять можно/)).not.toBeInTheDocument();
  // Плитка и кнопка — сколько принять на самом деле; предупреждение одно (баннер), без повторов в строках и внизу.
  expect(screen.getByText("Принять", { selector: ".l" }).nextElementSibling).toHaveTextContent("1 из 5");
  expect(screen.getByRole("button", { name: "Принять 1 шт · доработка 1 · брак 0" })).toBeDisabled();
  expect(screen.getAllByText(/Без годного замера КСВН/)).toHaveLength(1);
  const row = screen.getByRole("row", { name: /КБ4\.4/ });
  expect(within(row).getByText("нет замера")).toHaveClass("tone-warn");
  expect(within(row).getAllByTitle(gap).map((cell) => cell.textContent)).toEqual(["нет замера", "—"]);
  expect(screen.queryByText(/нельзя$/)).not.toBeInTheDocument();
  expect(screen.getAllByText("годен")).toHaveLength(1);   // только КБ4.1 с годным замером
  // Отсеяли всех без замера — отказа нет, принять можно остальное.
  for (const position of [2, 4, 11]) {
    fireEvent.click(screen.getByRole("checkbox", { name: `Отсеять FRX.831К.КБ4.${position}` }));
    fireEvent.click(screen.getByRole("button", { name: /5\.8\.1/ }));
    fireEvent.change(screen.getByLabelText(`Где и что именно: FRX.831К.КБ4.${position}`), { target: { value: "не померено" } });
  }
  expect(screen.queryByText(/Без годного замера КСВН/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Принять 1 шт · доработка 4 · брак 0" })).toBeEnabled();
});

it("warns, without blocking, about other measurements the ETK asks for, and reports them after accepting", async () => {
  const card = makeCard({ columns: [{ key: "vswr", title: "КСВН" }, { key: "continuity", title: "Прозвонка" }] });
  card.items = [card.items[0], ...[2, 4, 11].map((position) => ({ ...card.items[1], serial_id: `m${position}`, number: `FRX.831К.КБ4.${position}`, position, missing: ["continuity"] })), card.items[2]];
  show(card);
  const warning = await screen.findByText(/ЭТК требует замер изделия/);
  expect(warning).toHaveTextContent("ЭТК требует замер изделия, замера нет у 3 шт.: прозвонка — FRX.831К.КБ4.2, .4, .11. Принять можно — в паспорт идут только выполненные замеры.");
  expect(screen.getByText(/Отсеяно автоматически/)).toHaveTextContent("FRX.831К.КБ4.3 — последний замер КСВН негоден");
  expect(within(screen.getByRole("row", { name: /КБ4\.4/ })).getByText("нет замера")).toHaveClass("tone-warn");
  // Отсеянное с «нет замера» уходит из предупреждения: его не принимают.
  fireEvent.click(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.11" }));
  expect(warning).toHaveTextContent("замера нет у 2 шт.: прозвонка — FRX.831К.КБ4.2, .4.");
  fireEvent.click(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.11" }));
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 4, rework: 1, rejected: 0, unmeasured: 3, defect_numbers: [], passport: "" });
  const submit = screen.getByRole("button", { name: "Принять 4 шт · доработка 1 · брак 0" });
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(await screen.findByText(/без замера по ЭТК/)).toHaveTextContent("без замера по ЭТК: 3 шт. — в паспорте только выполненные замеры");
});

it("shortens a list of factory numbers after the first one", async () => {
  const { shortNumbers } = await import("./QcBatchAcceptWindow");
  expect(shortNumbers(["FRX.831К.КБ4.2", "FRX.831К.КБ4.3", "FRX.844Ж.КБ2.1"])).toBe("FRX.831К.КБ4.2, .3, FRX.844Ж.КБ2.1");
  expect(shortNumbers(["A.1", "A.2", "A.3"], 2)).toBe("A.1, .2 и ещё 1");
  expect(shortNumbers([])).toBe("");
});

it("with an unread ETK the window opens, says why nothing can be accepted and still lets everything be sifted", async () => {
  const reason = "ЭТК задания не прочитана — ОТК не принимает изделия и новый паспорт не выпускается, пока техкарта задания не откроется; брак и доработку записать можно";
  show(makeCard({ etk_unread: reason }));
  await screen.findByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.3" });
  expect(screen.getByText(reason)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Принять 2 шт/ })).toBeDisabled();
});

it("keeps the server's VSWR refusal of a sample's group when the sample itself is sifted", async () => {
  const card = makeCard();
  const sampleGap = "образец выборки FRX.831К.КБ4.1: не измерен";
  card.items = [{ ...card.items[0], values: {}, missing: ["vswr"], vswr_gap: "нет годного замера КСВН" },
    { ...card.items[1], missing: ["vswr"], vswr_gap: sampleGap }];
  show(card);
  await screen.findByText(/Без годного замера КСВН принять нельзя/);
  fireEvent.click(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.1" }));
  fireEvent.click(screen.getByRole("button", { name: /5\.8\.1/ }));
  fireEvent.change(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.1"), { target: { value: "конец А" } });
  // Сервер покрытие группы отсевом образца не снимает — окно тоже (запрет — из `vswr_gap` каждого изделия).
  expect(screen.getByRole("alert")).toHaveTextContent("Без годного замера КСВН принять нельзя: FRX.831К.КБ4.2 — измерьте или отсейте.");
  expect(screen.getByRole("button", { name: /^Принять 0 шт ·/ })).toBeDisabled();
  expect(screen.getByText("нет замера")).toHaveAttribute("title", sampleGap);
});

it("shows the defect columns only once something is sifted and makes the whole cell the sift target", async () => {
  show(makeCard({ items: makeCard().items.slice(0, 2) }));
  const table = await screen.findByRole("table", { name: "Изделия партии" });
  const headers = () => within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
  expect(headers()).toEqual(["Отсеять", "Заводской №", "Сдано", "КСВН", "Решение"]);
  const box = screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.2" });
  expect(box.closest("label")).toHaveClass("qca-cb");
  fireEvent.click(box);
  expect(headers()).toEqual(["Отсеять", "Заводской №", "Сдано", "КСВН", "Дефект по СТО", "Где и что именно", "Класс", "Решение"]);
});

// Обход 26.12.2026: сканер при русской раскладке; брак решают на доске ОТК, а не в «Ресурсном планировании».
it("sifts an item scanned in the Russian layout and still finds a number typed by hand in Cyrillic", async () => {
  show();
  const scan = await screen.findByLabelText("Номер изделия для отсева");
  fireEvent.change(scan, { target: { value: "АКЧю831ЛюЛИ4ю2" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.2" })).toBeChecked();
  fireEvent.change(scan, { target: { value: "FRX.831К.КБ4.1" } });
  fireEvent.keyDown(scan, { key: "Enter" });
  expect(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.1" })).toBeChecked();
});

it("sends the reject decision to the tab where it is really taken", async () => {
  const card = makeCard();
  show(card);
  expect(await screen.findByText(/решение по нему на доске ОТК, вкладка «Брак и доработка»/)).toBeInTheDocument();
  expect(screen.queryByText(/Ресурсном планировании/)).not.toBeInTheDocument();
});

it("offers every failed check of a blocked item, a size without an STO code under the name of the check", async () => {
  const card = makeCard();
  card.items[2] = { ...card.items[2], blocked: "«Размеры» — не годно", suggest: null,
    suggestions: [{ code: "5.8.1", name: "КСВН вне нормы", location: "1,82 > 1,70" }, { code: null, name: "Размеры — не годно", location: "510 мм; требование: длина 500 мм" }] } as (typeof card.items)[number];
  show(card);
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 2, rework: 1, rejected: 0, unmeasured: 0, defect_numbers: [], passport: "" });
  const submit = await screen.findByRole("button", { name: "Принять 2 шт · доработка 1 · брак 0" });
  expect(submit).toBeEnabled();
  expect(screen.getByRole("row", { name: /КБ4\.3/ })).toHaveTextContent("5.8.1 КСВН вне нормы +1");
  fireEvent.click(submit);
  await waitFor(() => expect(post).toHaveBeenCalledWith("t4", 7, [{ serial_id: "s3", decision: "rework", defects: [
    { code: "5.8.1", location: "1,82 > 1,70" }, { code: null, name: "Размеры — не годно", location: "510 мм; требование: длина 500 мм" }] }], expect.any(Array)));
});

// Владелец 28.12.2026: измеренные принимаются, неизмеренные остаются ждать замера в той же партии.
const waitingCard = (extra: Partial<QcBatchAcceptCard> = {}) => {
  const card = makeCard({ leaves_waiting: true, ...extra });
  const gap = { missing: ["vswr"], vswr_gap: "нет годного замера КСВН" };
  card.items = [{ ...card.items[0], waits: "" }, ...[2, 4].map((position) => ({ ...card.items[1], ...gap, serial_id: `m${position}`, number: `FRX.831К.КБ4.${position}`, position, waits: "Ждёт замера" })),
    { ...card.items[1], ...gap, serial_id: "h5", number: "FRX.831К.КБ4.5", position: 5, values: { vswr: { text: "1,55", bad: false } }, waits: "Ждёт подтверждения замера",
      blocked: "замер ждёт подтверждения", suggest: { code: "5.8.1", location: "замер 1,55" } },
    { ...card.items[2], waits: "" }];
  return card;
};

it("says before the press who is accepted and who stays waiting, and sends exactly that", async () => {
  show(waitingCard());
  const submit = await screen.findByRole("button", { name: "Принять 1 измеренное · 3 ждут замера · доработка 1 · брак 0" });
  expect(submit).toBeEnabled();
  // Ни отказа, ни автоотсева у ждущих: дефекта у неизмеренного нет.
  expect(screen.queryByText(/принять нельзя: FRX\.831К\.КБ4\.2/)).not.toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.5" })).not.toBeChecked();
  expect(screen.getByText(/Останутся в партии/)).toHaveTextContent(
    "Останутся в партии — ждут замера: FRX.831К.КБ4.2, .4; ждёт подтверждения замера: FRX.831К.КБ4.5. Их примете следующим разом, после замера. Коробки закроются, когда ждущих не останется.");
  expect(screen.getByText("Ждут замера", { selector: ".l" }).nextElementSibling).toHaveTextContent("3");
  expect(screen.getByText("Принять", { selector: ".l" }).nextElementSibling).toHaveTextContent("1");
  expect(within(screen.getByRole("row", { name: /КБ4\.4/ })).getByText("ждёт замера")).toBeInTheDocument();
  expect(screen.getAllByText("годен")).toHaveLength(1);
  expect(screen.getByText(/Отсеяно автоматически/)).not.toHaveTextContent("КБ4.5");
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 1, rework: 1, rejected: 0, unmeasured: 0, defect_numbers: [], passport: "waiting", waiting: 3 });
  fireEvent.click(submit);
  await waitFor(() => expect(post).toHaveBeenCalledWith("t4", 7, [expect.objectContaining({ serial_id: "s3" })], ["s1", "m2", "m4", "h5", "s3"], ["m2", "m4", "h5"]));
  const done = await screen.findByRole("status");
  expect(done).toHaveTextContent("Измеренные приняты");
  expect(done).not.toHaveTextContent("Партия принята");
  expect(done).toHaveTextContent("Остались в партии: 3 ждут замера. Коробки закроются, когда ждущих не останется");
  expect(done).toHaveTextContent("Паспорт партии — после приёмки остальных");
});

it("lets a waiting item be sifted by hand with the server's hint, and takes it back", async () => {
  show(waitingCard());
  const box = await screen.findByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.5" });
  fireEvent.click(box);
  expect(screen.getByRole("row", { name: /КБ4\.5/ })).toHaveTextContent("5.8.1 КСВН вне нормы");
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 1, rework: 2, rejected: 0, unmeasured: 0, defect_numbers: [], passport: "", waiting: 2 });
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 измеренное · 2 ждут замера · доработка 2 · брак 0" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0][4]).toEqual(["m2", "m4"]);
});

it("has nothing to press when every item waits for its measurement, and only sifts when something is sifted", async () => {
  const card = waitingCard();
  card.items = card.items.slice(1, 3);
  show(card);
  const submit = await screen.findByRole("button", { name: "Принять 0 шт · 2 ждут замера" });
  expect(submit).toBeDisabled();
  expect(screen.getByText("принимать нечего: 2 ждут замера")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox", { name: "Отсеять FRX.831К.КБ4.2" }));
  fireEvent.click(screen.getByRole("button", { name: /5\.2\.3/ }));
  fireEvent.change(screen.getByLabelText("Где и что именно: FRX.831К.КБ4.2"), { target: { value: "конец Б" } });
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 0, rework: 0, rejected: 1, unmeasured: 0, defect_numbers: ["Б-3"], passport: "", waiting: 1 });
  fireEvent.click(screen.getByRole("button", { name: "Отсеять 1 шт · доработка 0 · брак 1 · 1 ждёт замера" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(await screen.findByRole("status")).toHaveTextContent("Отсев записан");
});

it("sends no waiting list to a server that does not leave items waiting, whatever the items say", async () => {
  const card = makeCard({ items: makeCard().items.slice(0, 2).map((item) => ({ ...item, waits: "Ждёт замера" })) });
  show(card);
  const post = vi.spyOn(qualityApi, "postBatchAccept").mockResolvedValue({ accepted: 2, rework: 0, rejected: 0, unmeasured: 0, defect_numbers: [], passport: "" });
  fireEvent.click(await screen.findByRole("button", { name: "Принять 2 шт" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("t4", 7, [], ["s1", "s2"]));
  expect(await screen.findByRole("status")).toHaveTextContent("Партия принята");
});

it.each([
  [{ accept: 12, own: true, waiting: "5 ждут замера", rework: 0, reject: 0 }, "Принять 12 измеренных · 5 ждут замера"],
  [{ accept: 21, own: true, waiting: "1 ждёт замера", rework: 0, reject: 0 }, "Принять 21 измеренное · 1 ждёт замера"],
  [{ accept: 9, own: false, waiting: "11 ждут замера", rework: 0, reject: 0 }, "Принять 9 шт · 11 ждут замера"],   // партия по образцу
  [{ accept: 9, own: true, waiting: "", rework: 1, reject: 2 }, "Принять 9 шт · доработка 1 · брак 2"],
  [{ accept: 0, own: true, waiting: "", rework: 1, reject: 2 }, "Отсеять 3 шт · доработка 1 · брак 2"],
])("names in numbers what the button will do: %o", (state, label) => { expect(acceptLabel(state)).toBe(label); });

it("keeps an item with a size nobody marked in the batch, in its own words, and says what to do", async () => {
  const card = waitingCard();
  card.items = [card.items[0], card.items[1], { ...card.items[0], serial_id: "z6", number: "FRX.831К.КБ4.6", position: 6, blocked: "«Размеры»: 500 мм без отметки — отметьте «Годно» или «Не годно»", waits: "Ждёт отметки размера" }];
  show(card);
  expect(await screen.findByRole("button", { name: "Принять 1 измеренное · 1 ждёт замера, 1 ждёт отметки размера" })).toBeEnabled();
  expect(screen.getByText(/Останутся в партии/)).toHaveTextContent("ждёт отметки размера: FRX.831К.КБ4.6 — поставьте в карточке изделия «Годно» или «Не годно». Их примете следующим разом, после замера или отметки.");
  expect(screen.getByText("Ждут замера или отметки", { selector: ".l" }).nextElementSibling).toHaveTextContent("2");
  expect(screen.getByText("ждёт отметки размера", { selector: ".qcb-tag" })).toHaveAttribute("title", "«Размеры»: 500 мм без отметки — отметьте «Годно» или «Не годно»");
});
