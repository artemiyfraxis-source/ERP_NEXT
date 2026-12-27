import { describe, expect, it } from "vitest";
import { acceptRowText, acceptable, buildBoard, closingGaps, foldedByDefault, handedCount, refindCard, kbCompact, kbSummary, matchesFilter, nameParts, NO_FILTER, shipmentBlocker, productionGroups, shipmentGapCells, splitGaps, stageGapWords, todoView, trackWait, type BoardRights } from "./intakeBoard";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";
import { formatNumber, formatNumber as formatNumberRaw } from "./format";
import { handedOf, leftOf } from "./IntakeWindow";
import { num } from "./intakeStages";

const warehouse: BoardRights = { canManage: false, canWarehouse: true, canDispatch: true };
const manager: BoardRights = { canManage: true, canWarehouse: false, canDispatch: true };
const both: BoardRights = { canManage: true, canWarehouse: true, canDispatch: true };
const nobody: BoardRights = { canManage: false, canWarehouse: false, canDispatch: false };
const now = new Date("2026-11-09T12:00:00+01:00");
/** Количество строки КБ держит части неразрывными пробелами — сравниваем текст с обычными. */
const plain = (text: string) => text.replace(/\u00a0/g, " ");

const row = (over: Partial<IntakeRow> = {}) => ({
  project: "591К.3", customer: "Заказчик", deadline: "2026-11-12", item_index: "КБ1", name: "Жгут", unit: "шт", stage: "В работе", project_stage: "В работе",
  needed: "40", launched: "40", delivered: "0", accepted: "0", packed: "0", sent: "0", remaining: "40", good_id: "g1", good_version: 1, grn: null, location: "", tasks: [], ...over,
}) as IntakeRow;
const ship = (over: Partial<DispatchShipment> = {}) => ({
  id: "s1", number: "ОТГ-1", version: 1, created_at: "2026-11-05T09:00:00", status: "Упакована", customer: "К", receiver: "", shipping_point: "", contact: "", phone: "", terms: null, carrier: "",
  deadline: null, upd_type: null, upd_number: "", upd_date: null, upd_url: "", pl_number: "PL1-1", dn_number: "DN1-1", track_number: "", packed_at: null, shipped_at: null, manager: "", note: "", tk_note: "",
  places: 1, weight: "", boxes: [], inherited: [], missing_data: [], missing_ship: [], ready_to_ship: false,
  lines: [{ id: "l", good_id: "g", project: "828К.", item_index: "КБ3", article: "", name: "Жгут", requested: "1", picked: "1", shortage: "0", unit: "шт", grn: null }], ...over,
}) as unknown as DispatchShipment;

describe("kbSummary", () => {
  it("одна КБ — с именем, до трёх — через запятую, дальше «и ещё N»", () => {
    expect(kbSummary([{ item_index: "КБ3", name: "Жгут для ТМЛР.465484.016" }])).toBe("КБ3 Жгут для ТМЛР.465484.016");
    expect(kbSummary(["КБ1", "КБ2", "КБ3", "КБ4", "КБ5"].map((item_index) => ({ item_index, name: "Кабель" })))).toBe("КБ1 Кабель, КБ2 Кабель, КБ3 Кабель и ещё 2");
  });
});

describe("kbCompact — КБ на карточке без имён", () => {
  const kbs = (...list: string[]) => list.map((item_index) => ({ item_index }));
  it("подряд — диапазоном, вразброс — до трёх и число КБ, одна-две — как есть", () => {
    expect(kbCompact(kbs("КБ3"))).toBe("КБ3");
    expect(kbCompact(kbs("КБ1", "КБ2"))).toBe("КБ1, КБ2");
    expect(kbCompact(Array.from({ length: 41 }, (_, index) => ({ item_index: `КБ${41 - index}` })))).toBe("КБ1–КБ41");
    expect(kbCompact(kbs("КБ5", "КБ1", "КБ3"))).toBe("КБ1, КБ3, КБ5 · 3 КБ");
    expect(kbCompact(kbs("КБ1", "КБ2", "КБ3", "КБ4", "КБ7", "КБ9", "КБ12", "КБ1"))).toBe("КБ1–КБ4, КБ7, КБ9… · 7 КБ");
  });
});

describe("карточка без сроков и прогнозов (владелец 02.12)", () => {
  it("на карточке нет ни срока, ни прогноза; цех ничего не сдал — «В работе в цехе» с кнопкой «досрочно» только в «⋯»", () => {
    const [production] = buildBoard({ rows: [row({ deadline: "2026-11-10" })], shipments: [], addressees: [], rights: warehouse, now });
    expect(production).not.toHaveProperty("due");
    expect(production).not.toHaveProperty("forecast");
    expect(production.group).toBe("work");
    expect(production.stage).toBe("В работе");
    expect(production.kbRows.map((kb) => [kb.index, kb.name, kb.qty])).toEqual([["КБ1", "Жгут", "в работе"]]);
    expect(production.action).toBeNull();
    expect(production.extra).toEqual([{ id: "accept", label: "Принять досрочно…" }]);
    expect(matchesFilter(production, { ...NO_FILTER, query: "591" })).toBe(true);
  });

  it("сданное цехом: строка на КБ — «сдано цехом 40 · заказано 100» / «сдано цехом 12 · заказано 12», остальные КБ — приглушённой строкой, кнопка «Принять N КБ…»", () => {
    const rows = [row({ item_index: "КБ3", needed: "100", launched: "100", delivered: "40", remaining: "100" }), row({ item_index: "КБ7", needed: "12", launched: "12", delivered: "12", remaining: "12" }),
      row({ item_index: "КБ9", needed: "5", launched: "5", delivered: "0", remaining: "5" })];
    const [card] = buildBoard({ rows, shipments: [], addressees: [], rights: warehouse, now });
    expect(card.group).toBe("handed");
    expect(card.kbRows.map((kb) => [kb.index, plain(kb.qty), kb.pill?.text])).toEqual([["КБ3", "сдано цехом 40 · заказано 100", "ждёт приёмки"], ["КБ7", "сдано цехом 12 · заказано 12", "ждёт приёмки"]]);
    expect(card.more).toBe("ещё 1 КБ в работе, цех их пока не сдавал");
    expect(card.kbCount).toBe(3);
    expect(card.action).toEqual({ id: "accept", label: "Принять 2 КБ…" });
    const [one] = buildBoard({ rows: [row({ delivered: "12" })], shipments: [], addressees: [], rights: warehouse, now });
    expect(one.action).toEqual({ id: "accept", label: "Принять КБ1…" });
    expect(buildBoard({ rows: [row({ delivered: "12" })], shipments: [], addressees: [], rights: manager, now })[0].action).toBeNull();
  });

  it("«В ожидании» — как раньше, отдельной карточкой", () => {
    const [card] = buildBoard({ rows: [row({ stage: "Новый", project_stage: "Новый", launched: "0", delivered: "0", remaining: "40" })], shipments: [], addressees: [], rights: warehouse, now });
    expect(card.group).toBe("waiting");
    expect(card.stage).toBe("Новый");
    expect(card.kbRows.map((kb) => [kb.index, kb.name, kb.qty])).toEqual([["КБ1", "Жгут", "не начато"]]);
  });
});

describe("группы колонки «Производство» — наши этапы КБ", () => {
  const board = (rows: IntakeRow[], rights: BoardRights = warehouse) => buildBoard({ rows, shipments: [], addressees: [], rights, now });
  const stage = (word: string) => ({ stage: word, project_stage: word });

  it("проект с КБ на разных этапах — по карточке в каждой группе, только со своими КБ; группы ближе к складу — выше", () => {
    const cards = board([
      row({ item_index: "КБ1", ...stage("Готово"), delivered: "40", remaining: "40" }), row({ item_index: "КБ2", ...stage("В работе") }),
      row({ item_index: "КБ3", ...stage("Новый"), launched: "0" }), row({ item_index: "КБ4", ...stage("ОТК пройден"), delivered: "40", remaining: "40" }),
      row({ item_index: "КБ5", ...stage("В работе") }),
    ]);
    const groups = productionGroups(cards);
    expect(groups.map((group) => group.stage)).toEqual(["ОТК пройден", "Готово", "В работе", "Новый"]);
    expect(groups.map((group) => group.cards.map((card) => card.kbs.map((kb) => kb.item_index)))).toEqual([[["КБ4"]], [["КБ1"]], [["КБ2", "КБ5"]], [["КБ3"]]]);
    expect(cards.map((card) => card.id)).toHaveLength(new Set(cards.map((card) => card.id)).size);
  });

  it("свёрнуты по умолчанию «Новый» и неизвестные слова; «В работе» и дальше открыты", () => {
    expect(["Новый", "Без этапа", "Что-то иное"].map((word) => foldedByDefault(word))).toEqual([true, true, true]);
    expect(["В работе", "Готово", "ОТК", "ОТК пройден"].map((word) => foldedByDefault(word))).toEqual([false, false, false, false]);
  });

  it("не начатая КБ того же этапа не принимается, в том числе досрочно; группа со сданным открыта, свёрнутая — «ждёт приёмки N КБ»", () => {
    const [card] = board([row({ ...stage("Новый"), launched: "0", delivered: "5" }), row({ item_index: "КБ2", ...stage("Новый"), launched: "0" })]);
    expect(card.started.map((kb) => kb.item_index)).toEqual(["КБ1"]);
    expect(acceptable(card, (kb) => kb.item_index === "КБ1" ? 5 : 0).map((kb) => kb.item_index)).toEqual(["КБ1"]);
    const [idle] = board([row({ ...stage("Новый"), launched: "0" })]);
    expect(idle.started).toEqual([]);
    expect(acceptable(idle, () => 0)).toEqual([]);
    expect(idle.extra).toEqual([]);
    expect(foldedByDefault("Новый", [idle])).toBe(true);
    expect(foldedByDefault("Новый", [card])).toBe(false);
    expect(handedCount([card, idle])).toBe(1);
  });

  it("открытая карточка после перехода КБ на другой этап находится заново: те же КБ, иначе тот же проект", () => {
    const before = board([row({ ...stage("В работе") }), row({ item_index: "КБ2", ...stage("В работе") })])[0];
    const after = board([row({ ...stage("Готово"), delivered: "40", remaining: "40" }), row({ item_index: "КБ2", ...stage("В работе") })]);
    expect(refindCard(after, before)?.kbs.map((kb) => kb.item_index)).toEqual(["КБ1"]);
    expect(refindCard(after.filter((card) => card.stage === "В работе"), before)?.id).toBe("p:591К.3:В работе");
    expect(refindCard(board([]), before)).toBeNull();
  });

  it("«Принять» — действие, а не группа: сданное цехом принимается с любого этапа, остальные КБ этапа — строкой «ещё N»", () => {
    const [work] = board([row({ ...stage("В работе"), delivered: "12" }), row({ item_index: "КБ2", ...stage("В работе") })]);
    expect(work.action).toEqual({ id: "accept", label: "Принять КБ1…" });
    expect(work.kbRows.map((kb) => [kb.index, kb.name, plain(kb.qty), kb.pill?.text])).toEqual([["КБ1", "Жгут", "сдано цехом 12 · заказано 40", "ждёт приёмки"]]);
    expect(work.more).toBe("ещё 1 КБ в работе, цех их пока не сдавал");
    // «Готово» и дальше: цех закончил, принимается всё, что осталось, — но это остаток заказа, а не сданное цехом.
    const [otk] = board([row({ ...stage("ОТК"), item_index: "КБ1" }), row({ item_index: "КБ2", ...stage("ОТК") })]);
    expect(otk.stage).toBe("ОТК");
    expect(otk.action).toEqual({ id: "accept", label: "Принять 2 КБ…" });
    expect(otk.kbRows.map((kb) => [plain(kb.qty), kb.pill?.text])).toEqual([["заказано 40", "можно принять"], ["заказано 40", "можно принять"]]);
    expect(board([row({ ...stage("Готово") })], manager)[0].action).toBeNull();
  });

  it("без сданного: до трёх строк «КБ · название · статус» и «ещё N КБ»", () => {
    const [card] = board(["КБ1", "КБ2", "КБ3", "КБ4", "КБ5"].map((item_index) => row({ item_index, name: `Сборка ${item_index}` })));
    expect(card.kbRows.map((kb) => [kb.index, kb.name, kb.qty])).toEqual([["КБ1", "Сборка КБ1", "в работе"], ["КБ2", "Сборка КБ2", "в работе"], ["КБ3", "Сборка КБ3", "в работе"]]);
    expect(card.more).toBe("ещё 2 КБ");
    expect(card.kbCount).toBe(5);
  });

  it("названия сборок — в «Принято» и в отправках; у одной КБ отгруженной — «КБ3 · название», подсказка — полные имена", () => {
    const [accepted] = board([row({ needed: "5", launched: "5", accepted: "5", remaining: "0", name: "Кабельная сборка КЖДГ.685691.001" })]);
    expect(accepted.column).toBe("accepted");
    expect(accepted.kbRows[0].name).toBe("Кабельная сборка КЖДГ.685691.001");
    const [packed] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship()] });
    expect(packed.kbRows[0].name).toBe("Жгут");
    const shipped = { status: "Отгружена", shipped_at: "2026-11-08" } as const;
    const [one] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship(shipped)] });
    expect(one.kbShort).toBe("КБ3 · Жгут");
    const two = ship({ ...shipped, lines: [ship().lines[0], { ...ship().lines[0], id: "l2", item_index: "КБ4", name: "Кабель длинного названия сборки" }] });
    const [many] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [two] });
    expect(many.kbShort).toBe("КБ3, КБ4");
    expect(many.kbLine).toBe("КБ3 Жгут, КБ4 Кабель длинного названия сборки");
  });
});

describe("кто что вносит: роли, а не имена", () => {
  const packed = (over: Partial<DispatchShipment> = {}, rights: BoardRights = both) => buildBoard({ rows: [], addressees: [], rights, now, shipments: [ship(over)] })[0];

  it("пробелы делятся по ролям: менеджер — доставка, адрес, телефон, УПД; склад — PL, DN, трек", () => {
    const gaps = ["условия доставки", "телефон получателя", "адрес доставки", "перевозчик", "тип УПД", "№ УПД", "файл УПД", "разрешение на отгрузку без УПД", "трек-номер", "DN не сформирован"];
    expect(splitGaps(gaps)).toEqual({ manager: ["способ доставки", "телефон", "адрес", "ТК", "тип УПД", "№ УПД", "файл УПД", "разрешение без УПД"], warehouse: ["трек-номер"] });
    const card = packed({ dn_number: "", missing_ship: ["DN не сформирован", "адрес доставки", "тип УПД"] });
    expect(card.todo).toEqual({ manager: ["адрес", "тип УПД"], warehouse: ["сформировать DN"] });
    expect(packed({ pl_number: "", dn_number: "" }).todo.warehouse).toEqual(["сформировать PL"]);
  });

  it("оба права (руководитель): оба блока «Менеджер · внести» и «Склад», кнопка — первое по порядку дело", () => {
    const card = packed({ dn_number: "", missing_ship: ["DN не сформирован", "адрес доставки"] });
    const view = todoView(card, both);
    // Кнопка «Сформировать DN» уже называет дело склада — блок его не повторяет.
    expect(card.action).toMatchObject({ id: "make-dn" });
    expect(view.blocks).toEqual([{ role: "manager", title: "Менеджер · внести", items: ["адрес"] }]);
    expect(view.waiting).toEqual([]);
    expect(card.action).toEqual({ id: "make-dn", label: "Сформировать DN" });
  });

  it("только менеджер: свой блок и «Внести данные…», чужое — строкой «ждём склад: …» без кнопки склада", () => {
    const over = { dn_number: "", missing_ship: ["DN не сформирован", "адрес доставки", "тип УПД"] };
    const card = packed(over, manager);
    expect(todoView(card, manager)).toEqual({ blocks: [{ role: "manager", title: "Менеджер · внести", items: ["адрес", "тип УПД"] }], waiting: ["ждём склад: сформировать DN"], ready: false });
    expect(card.action).toEqual({ id: "fill", label: "Внести данные…" });
    // Менеджер без чужой работы: PL/DN ему не по роли — кнопки склада нет, пока не внесёт своё.
    expect(packed({ dn_number: "", missing_ship: ["DN не сформирован"] }, manager).action).toBeNull();
  });

  it("только склад: свой блок и кнопка, чужое — «ждём менеджера: …»", () => {
    const card = packed({ dn_number: "", missing_ship: ["DN не сформирован", "адрес доставки", "тип УПД"] }, warehouse);
    expect(todoView(card, warehouse)).toEqual({ blocks: [], waiting: ["ждём менеджера: адрес, тип УПД"], ready: false });
    expect(card.action).toEqual({ id: "make-dn", label: "Сформировать DN" });
    // Склад уже сделал своё: остались данные менеджера — кнопки нет.
    expect(packed({ missing_ship: ["адрес доставки"] }, warehouse).action).toBeNull();
    expect(todoView(packed({ missing_ship: ["адрес доставки"] }, nobody), nobody).waiting).toEqual(["ждём менеджера: адрес"]);
  });

  it("«На отгрузку» без пробелов: зелёный блок, склад — «Отгрузить», менеджер — выключенная кнопка в окне", () => {
    const toShip = (rights: BoardRights) => buildBoard({ rows: [], addressees: [], rights, now, shipments: [ship({ ready_to_ship: true })] })[0];
    expect(todoView(toShip(warehouse), warehouse)).toEqual({ blocks: [], waiting: [], ready: true });
    expect(toShip(both).action).toEqual({ id: "ship", label: "Отгрузить" });
    expect(toShip(manager).action).toMatchObject({ id: "ship", disabled: true, note: "отгружает склад" });
  });

  it("«Принято»: нет разрешения — менеджер получает «Разрешить упаковку…», склад — «Упаковать» и ждёт менеджера; в «⋯» склад всё же может разрешить", () => {
    const rows = [row({ item_index: "КБ1", accepted: "5", remaining: "0", pack_permission_remaining: "5", grn: "FRX.26.000014" }), row({ item_index: "КБ2", accepted: "5", remaining: "0" })];
    const accepted = (rights: BoardRights) => buildBoard({ rows, shipments: [], addressees: [], rights, now }).filter((card) => card.column === "accepted")[0];
    const asWarehouse = accepted(warehouse);
    expect(asWarehouse.action).toEqual({ id: "pack", label: "Упаковать КБ1…" });
    expect(asWarehouse.extra).toEqual([{ id: "permit", label: "Разрешить упаковку…", items: ["КБ2"] }]);
    expect(asWarehouse.blocker).toEqual({ text: "КБ2: нет разрешения упаковки", who: "даёт менеджер" });
    expect(asWarehouse.kbRows.map((kb) => [kb.index, kb.qty.replace(/\s/g, " "), kb.pill?.text])).toEqual([["КБ1", "5 шт", "можно упаковать"], ["КБ2", "5 шт", "нет разрешения"]]);
    // Что не так — пилюля «нет разрешения» у КБ2; строка ниже говорит только, кого ждать.
    expect(todoView(asWarehouse, warehouse).waiting).toEqual(["ждём менеджера"]);
    const asManager = accepted(manager);
    expect(asManager.action).toEqual({ id: "permit", label: "Разрешить упаковку…", items: ["КБ2"] });
    expect(todoView(asManager, manager)).toEqual({ blocks: [], waiting: [], ready: false });
    expect(todoView(accepted(both), both)).toEqual({ blocks: [], waiting: [], ready: false });
    expect(accepted(both).action).toEqual({ id: "pack", label: "Упаковать КБ1…" });
  });
});

describe("buildBoard", () => {
  it("стадия отправки по статусу и готовности; закрытая старше 30 дней — не на доске", () => {
    const cards = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [
      ship({ id: "a" }), ship({ id: "b", ready_to_ship: true }), ship({ id: "c", status: "Собрана" }),
      ship({ id: "d", status: "Закрыта", shipped_at: "2026-11-01" }), ship({ id: "e", status: "Закрыта", shipped_at: "2026-09-01" }), ship({ id: "f", status: "Отменена" }),
    ] });
    expect(cards.map((card) => `${card.id}:${card.column}`).sort()).toEqual(["s:a:packed", "s:b:to_ship", "s:c:accepted", "s:d:shipped"]);
  });

  it("порядок дел в «Упаковано»: PL → DN → данные менеджера (УПД) → трек", () => {
    const action = (over: Partial<DispatchShipment>) => buildBoard({ rows: [], addressees: [], rights: both, now, shipments: [ship(over)] })[0].action?.id;
    expect(action({ pl_number: "", missing_ship: ["тип УПД"] })).toBe("make-pl");
    // Слова сервера: PL выдан, DN нет — `missing_ship` содержит «DN не сформирован» (`shipping_gaps`).
    expect(action({ dn_number: "", missing_ship: ["DN не сформирован", "тип УПД"] })).toBe("make-dn");
    expect(action({ missing_ship: ["№ УПД", "трек-номер"] })).toBe("enter-upd-number");
    expect(action({ terms: "ДОСТАВКА ТК", carrier: "СДЭК", missing_ship: ["трек-номер"], ready_for_track: true })).toBe("enter-track");
    expect(action({ missing_ship: ["адрес доставки"] })).toBe("fill");
    expect(action({ missing_ship: ["разрешение на отгрузку без УПД"] })).toBeUndefined();
  });

  it("«Отгружено»: блокер — по правилам закрытия (№ УПД, файл, трек, дата); УПД — менеджеру, трек — складу", () => {
    const shipped: Partial<DispatchShipment> = { status: "Отгружена", shipped_at: "2026-11-08", missing_data: ["адрес доставки"], missing_ship: ["адрес доставки", "DN не сформирован"], dn_number: "" };
    const [open] = buildBoard({ rows: [], addressees: [], rights: both, now, shipments: [ship({ ...shipped, upd_type: "БУМАГА" })] });
    expect(open.blocker).toEqual({ text: "не закрыта — нет: № УПД, файл УПД", who: "закроется сама: вносит склад или менеджер" });
    expect(open.action).toEqual({ id: "enter-upd-number", label: "Вписать № УПД…" });
    expect(open.todo).toEqual({ manager: ["№ УПД", "файл УПД"], warehouse: [] });
    expect(open.brief).toBe("отгружено 08.11");
    // Отгружена «без УПД»: № нет, закрыться она не может — ведём менять тип УПД, а не обещаем «закроется сама».
    const [bare] = buildBoard({ rows: [], addressees: [], rights: both, now, shipments: [ship({ ...shipped, upd_type: "БЕЗ УПД" })] });
    expect(bare.action).toEqual({ id: "enter-upd", label: "Внести УПД…" });
    // Склад без менеджерских прав УПД не вносит — кнопки нет, но ждёт менеджера.
    const [bareWarehouse] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship({ ...shipped, upd_type: "БЕЗ УПД" })] });
    expect(bareWarehouse.action).toBeNull();
    // Файл есть, трека нет у доставки ТК — просим трек: это работа склада.
    const trackShipment = ship({ ...shipped, upd_number: "У-1", upd_url: "/f", terms: "ДОСТАВКА ТК", carrier: "СДЭК" });
    const [track] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [trackShipment] });
    expect(track.blocker).toEqual({ text: "не закрыта — нет: трек-номер", who: "закроется сама: вписывает склад" });
    expect(track.action).toEqual({ id: "enter-track", label: "Вписать трек…" });
    expect(track.todo).toEqual({ manager: [], warehouse: ["трек-номер"] });
    expect(buildBoard({ rows: [], addressees: [], rights: manager, now, shipments: [trackShipment] })[0].action).toBeNull();
    const [done] = buildBoard({ rows: [], addressees: [], rights: both, now, shipments: [ship({ ...shipped, upd_number: "У-1", upd_url: "/f" })] });
    expect(done.blocker).toBeNull();
    expect(done.todo).toEqual({ manager: [], warehouse: [] });
    const [closed] = buildBoard({ rows: [], addressees: [], rights: both, now, shipments: [ship({ status: "Закрыта", shipped_at: "2026-11-08" })] });
    expect(closed.closed).toBe(true);
    expect(closed.action).toBeNull();
  });

  it("«Новая» без набранного — «ничего не набрано» и окно упаковки, а не «Сформировать PL»; «Собрана» с ready_to_ship — на отгрузку", () => {
    const empty = ship({ status: "Новая", pl_number: "", dn_number: "", lines: [{ ...ship().lines[0], picked: "0" }] });
    const [card] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [empty] });
    expect(card.column).toBe("accepted");
    expect(card.blocker).toEqual({ text: "ничего не набрано", who: "набирает склад в окне упаковки" });
    expect(card.todo.warehouse).toEqual(["набрать позиции"]);
    expect(card.action).toEqual({ id: "pack", label: "Открыть упаковку…" });
    const [assembled] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship({ status: "Собрана", ready_to_ship: true })] });
    expect(assembled.column).toBe("to_ship");
    expect(assembled.action).toEqual({ id: "ship", label: "Отгрузить" });
    const [picked] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship({ status: "Собрана", pl_number: "" })] });
    expect(picked.action).toEqual({ id: "make-pl", label: "Сформировать PL" });
  });

  it("КБ упакованной отправки: количество и ГРН; слово колонки в строке не повторяется", () => {
    const [card] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship({ lines: [{ ...ship().lines[0], grn: "FRX.26.000021", picked: "2000" }] })] });
    expect(card.kbRows.map((kb) => [kb.index, kb.grns, kb.pill])).toEqual([["КБ3", ["FRX.26.000021"], null]]);
  });
});

describe("shipmentBlocker и фильтры", () => {
  it("называет, кто вносит: трек — склад, без УПД — ПИН", () => {
    expect(shipmentBlocker(ship({ missing_ship: ["трек-номер"] }))).toEqual({ text: "нет: трек-номер", who: "вписывает склад после УПД и ТК" });
    expect(shipmentBlocker(ship({ missing_ship: ["разрешение на отгрузку без УПД"] }))?.who).toBe("разрешает уполномоченный по ПИН");
    expect(shipmentBlocker(ship())).toBeNull();
    expect(shipmentBlocker(ship({ dn_number: "", missing_ship: ["DN не сформирован"] }))).toEqual({ text: "нет: DN", who: "формирует склад или менеджер" });
  });

  it("поиск по словам и «Заказчик»; фильтра по сроку больше нет", () => {
    const [card] = buildBoard({ rows: [], addressees: [], rights: warehouse, now, shipments: [ship({ deadline: "2026-11-11", track_number: "TRK-77" })] });
    expect(matchesFilter(card, { ...NO_FILTER, query: "trk-77 pl1" })).toBe(true);
    expect(matchesFilter(card, { ...NO_FILTER, query: "нет-такого" })).toBe(false);
    expect(matchesFilter(card, { ...NO_FILTER, customer: "Другой" })).toBe(false);
    expect(NO_FILTER).not.toHaveProperty("hot");
  });
});

describe("shipmentGapCells — один источник пробелов для доски и таблицы", () => {
  const shipped = (over: Partial<DispatchShipment> = {}) => ship({ status: "Отгружена", shipped_at: "2026-11-08", upd_number: "498", upd_type: "БУМАГА", track_number: "T", terms: "САМОВЫВОЗ", ...over });
  it("отгружена: только то, что просит доска (файл УПД), без адреса и телефона", () => {
    const shipment = shipped({ phone: "", shipping_point: "", receiver: "", missing_data: ["телефон получателя"], missing_ship: ["адрес доставки"] });
    expect(shipmentGapCells(shipment)).toEqual([{ word: "файл УПД", field: "upd_url", role: "manager" }]);
    const [card] = buildBoard({ rows: [], shipments: [shipment], addressees: [], rights: manager, now });
    expect(card.todo.manager).toEqual(shipmentGapCells(shipment).map((gap) => gap.word));
  });
  it("упакована: слова сервера без DN; трек — склад", () => {
    const shipment = ship({ missing_data: ["DN не сформирован", "телефон получателя"], missing_ship: ["№ УПД", "трек-номер"] });
    expect(shipmentGapCells(shipment).map((gap) => [gap.field, gap.role])).toEqual([["phone", "manager"], ["upd_number", "manager"], ["track_number", "warehouse"]]);
    const [card] = buildBoard({ rows: [], shipments: [shipment], addressees: [], rights: both, now });
    expect([...card.todo.manager, ...card.todo.warehouse].sort()).toEqual(["телефон", "№ УПД", "трек-номер"].sort());
  });
  it("закрытая и готовая к отгрузке — без пробелов", () => {
    expect(shipmentGapCells(ship({ status: "Закрыта", missing_ship: ["№ УПД"] }))).toEqual([]);
    expect(shipmentGapCells(ship({ ready_to_ship: true, missing_ship: ["№ УПД"] }))).toEqual([]);
  });
});

describe("INT-04: имена КБ на карточке — целиком, выделена различающаяся часть", () => {
  it("общее начало обозначения отделяется по точке, а не по середине числа", () => {
    expect(nameParts(["Жгут ЛКФТ.301.07.02500.18.203.00", "Жгут ЛКФТ.301.07.02500.18.208.00"]).map((part) => part.own)).toEqual(["203.00", "208.00"]);
    expect(nameParts(["ЛКФТ.301.07.02500.18.203.00 СБ", "ЛКФТ.301.07.02500.18.208.00 СБ"]).map((part) => part.own)).toEqual(["203.00 СБ", "208.00 СБ"]);
  });
});

describe("INT-13: трек не просят, пока ERP его не примет", () => {
  const cdek = { terms: "ДОСТАВКА ТК" as const, carrier: "СДЭК", upd_type: "БУМАГА" as const };
  const gapsOf = (over: Partial<DispatchShipment>) => shipmentGapCells(ship({ ...cdek, ...over })).map((gap) => `${gap.role}: ${gap.word}`);
  const card = (over: Partial<DispatchShipment>, rights = both) => buildBoard({ rows: [], shipments: [ship({ ...cdek, ...over })], addressees: [], rights, now })[0];
  it("нет № УПД или файла: в пробелах только работа менеджера, складу — ничего", () => {
    const noNumber = { missing_ship: ["№ УПД", "файл УПД", "трек-номер"], ready_for_track: false };
    expect(gapsOf(noNumber)).toEqual(["manager: № УПД", "manager: файл УПД"]);
    expect(card(noNumber).todo.warehouse).toEqual([]);
    expect(card(noNumber, warehouse).action).toBeNull();
    expect(gapsOf({ upd_number: "7", missing_ship: ["файл УПД", "трек-номер"], ready_for_track: false })).toEqual(["manager: файл УПД"]);
    expect(trackWait(ship({ ...cdek, ...noNumber }))).toBe("после УПД");
  });
  it("УПД есть (в том числе ЭДО), не хватает только трека — это работа склада и его кнопка", () => {
    const only = { upd_type: "ЭДО" as const, upd_number: "7", missing_ship: ["трек-номер"], ready_for_track: true };
    expect(gapsOf(only)).toEqual(["warehouse: трек-номер"]);
    expect(card(only, warehouse).action?.id).toBe("enter-track");
    expect(trackWait(ship({ ...cdek, ...only }))).toBe("");
  });
  it("ждут не УПД, а адреса — так и сказано; до упаковки — «после упаковки»; уехавшей трек вписывают сразу; самовывозу не нужен", () => {
    expect(trackWait(ship({ ...cdek, missing_ship: ["адрес доставки", "трек-номер"], ready_for_track: false }))).toBe("после данных отправки");
    expect(trackWait(ship({ ...cdek, missing_ship: ["адрес доставки", "№ УПД", "трек-номер"], ready_for_track: false }))).toBe("после УПД и данных отправки");
    expect(trackWait(ship({ ...cdek, status: "Собрана", missing_ship: ["№ УПД", "трек-номер"], ready_for_track: false }))).toBe("после упаковки");
    expect(trackWait(ship({ ...cdek, status: "Отгружена", shipped_at: "2026-11-08", ready_for_track: false }))).toBe("");
    expect(trackWait(ship({ terms: "САМОВЫВОЗ", missing_ship: ["№ УПД"], ready_for_track: false }))).toBe("");
  });
  it("старый ответ сервера без `ready_for_track`: решают слова пробелов", () => {
    expect(gapsOf({ missing_ship: ["№ УПД", "трек-номер"] })).toEqual(["manager: № УПД"]);
    expect(gapsOf({ missing_ship: ["трек-номер"] })).toEqual(["warehouse: трек-номер"]);
  });
});

describe("карточка отправки читается с одного взгляда (INT-21, INT-25)", () => {
  const line = (item_index: string) => ({ id: item_index, good_id: "g", project: "963К.1", item_index, article: "", name: "Жгут", requested: "1", picked: "1", shortage: "0", unit: "шт", grn: null });
  it("КБ — по номерам, слово колонки «упаковано» в строках не повторяется", () => {
    const [card] = buildBoard({ rows: [], shipments: [ship({ lines: ["КБ10", "КБ2", "КБ1"].map(line) } as Partial<DispatchShipment>)], addressees: [], rights: both, now });
    expect(card.kbRows.map((item) => item.index)).toEqual(["КБ1", "КБ2", "КБ10"]);
    expect(card.kbRows.every((item) => item.pill === null)).toBe(true);
  });
  it("до закрытия не хватает только файла УПД — `waitsFile`; нет ещё № или трека — нет", () => {
    const gone = { status: "Отгружена" as const, shipped_at: "2026-11-08", upd_type: "ЭДО" as const, upd_number: "УПД-1", terms: "САМОВЫВОЗ" as const };
    const waits = (over: Partial<DispatchShipment>) => buildBoard({ rows: [], shipments: [ship({ ...gone, ...over })], addressees: [], rights: both, now })[0].waitsFile;
    expect(waits({})).toBe(true);
    expect(waits({ upd_number: "" })).toBe(false);
    expect(waits({ terms: "ДОСТАВКА ТК", carrier: "СДЭК" })).toBe(false);
    expect(waits({ status: "Закрыта", upd_url: "/f/upd.pdf" })).toBe(false);
  });
});

describe("INT-07: недобор заявки на карточке доски", () => {
  it("строка с недобором показывает «недобор N» рядом с набранным", () => {
    const lines = [{ id: "l", good_id: "g", project: "614К.1", item_index: "КБ2", article: "", name: "Жгут", requested: "999", picked: "5", shortage: "994", unit: "шт", grn: null }];
    const cards = buildBoard({ rows: [], shipments: [ship({ status: "Новая", pl_number: "", dn_number: "", lines } as Partial<DispatchShipment>)], addressees: [], rights: warehouse, now });
    const card = cards.find((item) => item.shipment);
    expect(card?.kbRows[0].qty).toContain("5");
    expect(card?.kbRows[0].short).toBe("недобор 994");
  });
});

describe("отправка с null вместо строк (самовывоз, старые отправки)", () => {
  it("carrier, shipping_point и track_number = null: доска строится, карточка отправки несёт ожидаемые значения", () => {
    const nulls = { carrier: null, shipping_point: null, track_number: null, terms: "ДОСТАВКА ТК", status: "Упакована", ready_to_ship: false } as unknown as Partial<DispatchShipment>;
    for (const rights of [warehouse, manager, both, nobody]) {
      expect(() => buildBoard({ rows: [], shipments: [ship(nulls)], addressees: [], rights, now })).not.toThrow();
    }
    const [card] = buildBoard({ rows: [], shipments: [ship(nulls)], addressees: [], rights: both, now });
    expect(card.column).toBe("packed");
    expect(card.shipment?.track_number).toBeNull();
    expect(card.kbRows.map((kb) => [kb.index, kb.qty])).toEqual([["КБ3", "1\u00a0шт"]]);
    expect(card.blocker).toEqual(shipmentBlocker(ship(nulls)));
    expect(shipmentGapCells(ship(nulls)).map((cell) => cell.word)).toEqual(stageGapWords(ship(nulls)));
    const [picked] = buildBoard({ rows: [], shipments: [ship({ ...nulls, terms: "САМОВЫВОЗ", status: "Отгружена", shipped_at: "2026-11-08" } as Partial<DispatchShipment>)], addressees: [], rights: both, now });
    expect(picked.column).toBe("shipped");
    expect(picked.brief).toBe("отгружено 08.11");
  });
});

describe("строка КБ «Производства» = числа окна карточки (владелец 21.12: «сдали же 80, 50 и 300»)", () => {
  const board = (rows: IntakeRow[]) => buildBoard({ rows, shipments: [], addressees: [], rights: warehouse, now });
  const done = { stage: "Готово", project_stage: "Готово", tasks: [] };
  const only = (kb: IntakeRow) => { const [card] = board([kb]); expect(card.kbRows).toHaveLength(1); return { card, row: card.kbRows[0] }; };
  /** Каждое число строки — число той же колонки окна карточки: «Сдано цехом», «Принято» из «Заказано», «Остаток». */
  const sameAsWindow = (text: string, kb: IntakeRow) => {
    const qty = plain(text); const formatNumber = (value: number) => plain(formatNumberRaw(value));
    const of = (label: string) => qty.match(new RegExp(`${label} ([\\d\\s\u00a0,]+?)(?: из| ·|$)`))?.[1];
    if (handedOf(kb) > 0) expect(of("сдано цехом")).toBe(formatNumber(handedOf(kb))); else expect(qty).not.toContain("сдано цехом");
    if (num(kb.accepted) > 0) expect(of("принято")).toBe(formatNumber(num(kb.accepted))); else expect(qty).not.toContain("принято");
    if (of("осталось") !== undefined) expect(of("осталось")).toBe(formatNumber(leftOf(kb)));
    expect(qty).not.toMatch(/сдал/);
  };

  it.each([
    ["90", "80", "10"], ["70", "50", "20"], ["1000", "300", "700"],
  ])("заказано %s, принято %s, цех по заданиям не сдавал: «принято … · осталось …», без «ждёт приёмки», кнопка остаётся", (needed, accepted, left) => {
    const kb = row({ ...done, needed, launched: "0", delivered: "0", accepted, remaining: left });
    const { card, row: line } = only(kb);
    expect(plain(line.qty)).toBe(plain(`принято ${formatNumber(num(accepted))} из ${formatNumber(num(needed))} · осталось ${formatNumber(num(left))}`));
    expect(line.pill).toEqual({ text: "можно принять", tone: "wait" });
    sameAsWindow(plain(line.qty), kb);
    expect(card.stage).toBe("Готово");
    expect(card.action).toEqual({ id: "accept", label: "Принять КБ1…" });
    expect(handedCount([card])).toBe(0);
  });

  it("пометка остатка по этапу КБ: «Готово» / «ОТК» / «ОТК пройден» — «можно принять», до «Готово» — «можно принять досрочно»", () => {
    const rest = { needed: "90", accepted: "80", delivered: "0" };
    for (const word of ["Готово", "ОТК", "ОТК пройден"]) expect(acceptRowText({ ...rest, stage: word, project_stage: word }, 10).pill.text).toBe("можно принять");
    for (const word of ["В работе", "Новый", ""]) expect(acceptRowText({ ...rest, stage: word, project_stage: word }, 10).pill.text).toBe("можно принять досрочно");
    // Этап КБ пуст — по этапу проекта.
    expect(acceptRowText({ ...rest, stage: "", project_stage: "ОТК пройден" }, 10).pill.text).toBe("можно принять");
    // Сданное цехом — «ждёт приёмки» на любом этапе.
    expect(acceptRowText({ ...rest, delivered: "85", stage: "В работе", project_stage: "В работе" }, 5).pill.text).toBe("ждёт приёмки");
    expect(acceptRowText({ ...rest, delivered: "85", stage: "Готово", project_stage: "Готово" }, 10).pill.text).toBe("ждёт приёмки");
  });

  it("переносится только между частями: внутри части пробелы неразрывные", () => {
    expect(only(row({ ...done, needed: "90", delivered: "0", accepted: "80", remaining: "10" })).row.qty).toBe("принято\u00a080\u00a0из\u00a090 · осталось\u00a010");
  });

  it("1 000 — через formatNumber, как в окне", () => {
    expect(plain(only(row({ ...done, needed: "1000", delivered: "0", accepted: "300", remaining: "700" })).row.qty)).toBe(plain(`принято 300 из ${formatNumber(1000)} · осталось 700`));
  });

  it("цех сдал по заданиям и склад не принял: «сдано цехом 20 · принято 50 из 70», «ждёт приёмки»", () => {
    const kb = row({ needed: "70", launched: "70", delivered: "70", accepted: "50", remaining: "20" });
    const { card, row: line } = only(kb);
    expect([plain(line.qty), line.pill?.text]).toEqual(["сдано цехом 20 · принято 50 из 70", "ждёт приёмки"]);
    sameAsWindow(plain(line.qty), kb);
    expect(handedCount([card])).toBe(1);
  });

  it("и сдано, и остаток сверх сданного: оба числа, «ждёт приёмки» — за сданное", () => {
    const kb = row({ ...done, needed: "90", launched: "90", delivered: "60", accepted: "40", remaining: "50" });
    const { row: line } = only(kb);
    expect([plain(line.qty), line.pill?.text]).toEqual(["сдано цехом 20 · принято 40 из 90 · осталось 50", "ждёт приёмки"]);
    sameAsWindow(plain(line.qty), kb);
  });

  it("КБ разных состояний на одной карточке: свёрнутый заголовок считает только сданное", () => {
    const [card] = board([row({ ...done, delivered: "0", accepted: "30", remaining: "10" }), row({ ...done, item_index: "КБ2", delivered: "40", accepted: "10", remaining: "30" })]);
    expect(card.kbRows.map((line) => [line.index, plain(line.qty), line.pill?.text])).toEqual([
      ["КБ1", "принято 30 из 40 · осталось 10", "можно принять"], ["КБ2", "сдано цехом 30 · принято 10 из 40", "ждёт приёмки"]]);
    expect(handedCount([card])).toBe(1);
  });

  it("принято больше заказа: «принято 95 из 90», остатка нет; сданное сверх — ждёт приёмки", () => {
    const kb = row({ needed: "90", launched: "100", delivered: "100", accepted: "95", remaining: "5" });
    const { row: line } = only(kb);
    expect([plain(line.qty), line.pill?.text]).toEqual(["сдано цехом 5 · принято 95 из 90", "ждёт приёмки"]);
    sameAsWindow(plain(line.qty), kb);
    // Всё принято, а принять ещё можно (принятое из запаса без заказа не в пределе): число доски, без «сдал».
    expect(plain(only(row({ ...done, needed: "90", delivered: "0", accepted: "90", remaining: "10" })).row.qty)).toBe("принято 90 из 90 · можно принять 10");
  });

  it("метры с дробью — те же числа, что в окне", () => {
    const kb = row({ ...done, unit: "м", needed: "12.5", delivered: "0", accepted: "7.25", remaining: "5.25" });
    const { row: line } = only(kb);
    expect(plain(line.qty)).toBe(plain(`принято ${formatNumber(7.25)} из ${formatNumber(12.5)} · осталось ${formatNumber(5.25)}`));
    sameAsWindow(plain(line.qty), kb);
  });

  it("без заказанного количества: только сданное и принятое", () => {
    const kb = row({ needed: "0", launched: "8", delivered: "8", accepted: "3", remaining: "5" });
    expect(plain(only(kb).row.qty)).toBe("сдано цехом 5 · принято 3");
    sameAsWindow(only(kb).row.qty, kb);
    expect(plain(only(row({ needed: "0", launched: "8", delivered: "8", accepted: "0", remaining: "8" })).row.qty)).toBe("сдано цехом 8");
  });

  it("старая строка без полей «сдано» и «принято» карточку не роняет", () => {
    const old = row({ ...done, remaining: "40" }) as unknown as Record<string, unknown>;
    delete old.delivered; delete old.accepted;
    const { row: line } = only(old as unknown as IntakeRow);
    expect([plain(line.qty), line.pill?.text]).toEqual(["заказано 40", "можно принять"]);
  });
});

describe("карточка не повторяет одно и то же (пилюля, блок, кнопка)", () => {
  const view = (todo: { manager: string[]; warehouse: string[] }, action: { id: string; label: string; disabled?: boolean } | null) =>
    todoView({ todo, shipReady: false, action } as never, { canManage: true, canWarehouse: true }).blocks.map((block) => block.items);
  it("один пробел, названный кнопкой, — только кнопка; два пробела остаются списком", () => {
    expect(view({ manager: ["файл УПД"], warehouse: [] }, { id: "enter-upd-file", label: "Загрузить УПД…" })).toEqual([]);
    expect(view({ manager: ["№ УПД", "файл УПД"], warehouse: [] }, { id: "enter-upd-number", label: "Вписать № УПД…" })).toEqual([["№ УПД", "файл УПД"]]);
    expect(view({ manager: [], warehouse: ["трек-номер"] }, { id: "enter-track", label: "Вписать трек…" })).toEqual([]);
  });
  it("кнопка про другое, выключенная или отсутствующая блок не убирает", () => {
    expect(view({ manager: ["адрес"], warehouse: [] }, { id: "fill", label: "Внести данные…" })).toEqual([["адрес"]]);
    expect(view({ manager: [], warehouse: ["трек-номер"] }, { id: "enter-track", label: "Вписать трек…", disabled: true })).toEqual([["трек-номер"]]);
    expect(view({ manager: [], warehouse: ["набрать позиции"] }, { id: "pack", label: "Открыть упаковку…" })).toEqual([["набрать позиции"]]);
    expect(view({ manager: [], warehouse: ["сформировать PL"] }, null)).toEqual([["сформировать PL"]]);
  });
});

it("отгруженной с файлом «не УПД» для закрытия не хватает файла УПД — это говорит сервер", () => {
  const left = { status: "Отгружена", upd_number: "77", upd_url: "/api/shipping/files/f1", terms: "САМОВЫВОЗ", carrier: "", track_number: "", shipped_at: "2026-12-27" } as unknown as DispatchShipment;
  expect(closingGaps(left)).toEqual([]);
  expect(closingGaps({ ...left, not_closed_why: "не УПД" } as DispatchShipment)).toEqual(["файл УПД"]);
});
