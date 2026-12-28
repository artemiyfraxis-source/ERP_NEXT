import { expect, it } from "vitest";
import { AUDIT_MODULES, auditActorName, auditDetails, auditEventName, auditModule, errorSummary, eventNameSearch } from "./auditLabels";

it("names events in Russian and falls back to the module for unknown ones", () => {
  expect(auditEventName("warehouse.written_off")).toBe("Списание со склада");
  expect(auditEventName("requests.reorder_requested")).toBe("Запрошена дозакупка");
  expect(auditEventName("shipping.something_new")).toBe("Отгрузка: прочее событие");
  expect(auditModule("techcards.project_issued")).toBe("Техкарты");
  expect(auditModule("requests.reorder_requested")).toBe("Заявки");
});

it("shows details without ids, UUIDs or [object Object]", () => {
  const text = auditDetails({
    task_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138",
    reason: "output",
    moves: [{ a: 1 }, { b: 2 }],
    quantity: 60,
    grn: "ГП.26.0000002",
    lot: "15e010b2-8450-4147-adc7-afc26e99b98b",
    inherited: [],
  });
  expect(text).toBe("причина: выработка · перемещений: 2 · кол-во: 60 · ГРН: ГП.26.0000002");
  expect(text).not.toMatch(/object Object|[0-9a-f]{8}-/);
});

it("folds per-line maps and trims decimal zeros", () => {
  expect(auditDetails({ "15e010b2-8450-4147-adc7-afc26e99b98b": 25 })).toBe("строк: 1");
  expect(auditDetails({ quantity: "39.000000", fields: ["carrier", "shipping_point"] })).toBe("кол-во: 39 · поля: перевозчик, адрес отгрузки");
});

it("names the journal wipe of a deleted project", () => {
  expect(auditEventName("production.plan_events_deleted")).toBe("Журнал проекта удалён");
  expect(auditDetails({ project: "708К.4", events: 4 })).toBe("проект: 708К.4 · записей: 4");
});

it("names the automatic fill after «Взять в работу» and its fields in Russian", () => {
  expect(auditEventName("procurement.autofilled")).toBe("Заполнено автоматически");
  expect(auditDetails({ legacy_id: "SM-20261004-01", fields: ["supplier", "site_name", "manufacturer", "country"] })).toBe(
    "поля: поставщик, наименование (сайт), изготовитель, страна",
  );
  // Audit U09: where the fill came from, and a site read without a certificate check.
  expect(auditDetails({ fields: ["site_name"], source: "www.chipdip.ru", tls: "не проверен" })).toBe(
    "поля: наименование (сайт) · источник: www.chipdip.ru · сертификат: не проверен",
  );
});

it("names the background retry and the login lock release in Russian", () => {
  expect(auditEventName("operations.outbox_retried")).toBe("Фоновое задание запущено повторно");
  expect(auditDetails({ topic: "warehouse.received", attempts: "5", error: "invalid payload" })).toBe(
    "задание: Приход на склад · попыток: 5 · ошибка: invalid payload",
  );
  expect(auditEventName("identity.login_lock_released")).toBe("Блокировка входа снята");
  expect(auditEventName("procurement.autofill_requested")).toBe("Автозаполнение строки закупки");
});

it("names «Готово» in the cutting queue and shows who pressed it, without the replay internals", () => {
  expect(auditEventName("production.cutting_queue_done")).toBe("Готово в очереди резки");
  expect(auditDetails({
    project: "708К.", item_index: "КБ3", task_number: "ПЗ-26-0007", quantity: 120, performer: "Оператор",
    pressed_by: "Мастер", operator_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", replay_key: "press-1",
    fingerprint: "ab12cd", result: { notice: "Готово", assigned: false },
  })).toBe("проект: 708К. · КБ: КБ3 · задание: ПЗ-26-0007 · кол-во: 120 · исполнитель: Оператор · нажал: Мастер");
  // A receipt written before the rename keeps `key` (the replay key) and no names; a plain `key` elsewhere stays.
  expect(auditDetails({ key: "press-1", fingerprint: "ab12cd", quantity: 3, result: { notice: "Готово" } })).toBe("кол-во: 3");
  expect(auditDetails({ key: "ООО Ромашка", supplier: "Ромашка" })).toBe("ключ: ООО Ромашка · поставщик: Ромашка");
});

it("names the access-level events and the level and flag details in Russian", () => {
  expect(auditEventName("identity.level_access_saved")).toBe("Доступы уровней сохранены");
  expect(auditEventName("identity.access_levels_migrated")).toBe("Роли переведены в уровни доступа");
  expect(auditEventName("identity.level_view_defaults_seeded")).toBe("Уровням открыт просмотр склада, закупки и приёмки");
  expect(auditEventName("identity.dormant_access_archived")).toBe("Исключения прежней роли с полным доступом убраны в архив");
  expect(auditDetails({ level: "tech_lead", changes: "3" })).toBe("уровень: Технический руководитель · изменения: 3");
  expect(auditDetails({ login: "petrov", access_level: "foreman", shop_worker: "да", site_master: "да" })).toBe(
    "логин: petrov · уровень доступа: Бригадир · монтажник: да · мастер площадки: да",
  );
  expect(auditDetails({ access_level: "unknown_level" })).toBe("уровень доступа: unknown_level");
});

it("names the acceptance rollback and reads the confirm beyond handed-over in words", () => {
  expect(auditEventName("shipping.accept_rolled_back")).toBe("Отгрузка: откат приёмки");
  expect(auditDetails({
    grn: "ГП.26.0000102", act_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", project: "708К.", item_index: "КБ20",
    quantity: "14", act_quantity: "14", reason: "приняли вне заданий", idempotency_key: "k-1",
  })).toBe("ГРН: ГП.26.0000102 · проект: 708К. · КБ: КБ20 · кол-во: 14 · кол-во по акту: 14 · причина: приняли вне заданий");
  expect(auditDetails({
    quantity: "15", grn: "ГП.26.0000102", reason: "Цех сдал по заданиям меньше: принято до тиража вне заданий",
    beyond_tasks: { confirmed_by: "Алексей", confirmed_by_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", handed_over: "1", accepted: "15", beyond: "14", has_tasks: true },
  })).toBe("кол-во: 15 · ГРН: ГП.26.0000102 · причина: Цех сдал по заданиям меньше: принято до тиража вне заданий · "
    + "Сдано по заданиям 1 · принято 15 · сверх 14 · подтвердил Алексей");
  expect(auditDetails({ beyond_tasks: { confirmed_by: "Алексей", handed_over: "0", accepted: "2", beyond: "2", has_tasks: false } }))
    .toBe("Заданий в ERP нет · принято 2 · сверх 2 · подтвердил Алексей");
  expect(auditDetails({ beyond_tasks: { handed_over: "0", accepted: "5", beyond: "5" } })).not.toMatch(/beyond|object/);
});

it("turns the technical details of identity events into Russian", () => {
  expect(auditDetails({ client_key: "client:12ca", identifier_hash: "ab" })).toBe("");
  expect(auditDetails({ client_key: "client:12ca", method: "pin" })).toBe("способ: PIN");
  expect(auditDetails({ login: "volkov.op", changes: "{}", password: "сменён" })).toBe("логин: volkov.op · пароль: изменён");
  expect(auditDetails({ login: "petrov", changes: JSON.stringify({ site: ["ЦАР", "ЖУК"], active: [true, false] }) }))
    .toBe("логин: petrov · изменения: площадка: ЦАР → ЖУК; активен: да → нет");
  expect(auditDetails({ login: "x", changes: JSON.stringify({ fulfillment: ["", "edit"], handout: ["view", "none"] }) }))
    .toBe("логин: x · изменения: Комплектация — набор (резерв): закрыт → полный; Выдача и возвраты со списанием: просмотр → закрыт");
  expect(auditDetails({ level: "pm", changes: JSON.stringify({ access_level: ["foreman", "pm"] }) }))
    .toBe("уровень: Менеджер по проектам · изменения: уровень доступа: Бригадир → Менеджер по проектам");
});

it("names system actors, extra sections and the events of the seeded journal without Latin", () => {
  expect(auditActorName("ERP Integration")).toBe("Интеграция ERP");
  expect(auditActorName("Identity")).toBe("Система входа");
  expect(auditActorName("Орлова Анна")).toBe("Орлова Анна");
  expect(auditModule("production.qc_accepted")).toBe("ОТК");
  expect(auditModule("production.instrument_registered")).toBe("Оборудование");
  expect(auditModule("production.launched")).toBe("Производство");
  expect(auditModule("identity.login_succeeded")).toBe("Сотрудники и вход");
  expect(AUDIT_MODULES.map((item) => item.label)).toEqual(expect.arrayContaining(["ОТК", "Оборудование", "Вход и выход"]));
  expect(eventNameSearch("заведён").types).toContain("identity.user_created");
  expect(eventNameSearch("  ")).toEqual({ types: [], truncated: false, tooShort: false });
  expect(eventNameSearch("о")).toEqual({ types: [], truncated: false, tooShort: true });
  expect(eventNameSearch("сохранён").types.length).toBeGreaterThan(0);
  expect(eventNameSearch("ена").truncated).toBe(true);
  // The event types and detail keys of the demo journal (stand 1, 303 events): nothing in Latin but the grey code line.
  const seeded: Array<[string, Record<string, unknown>]> = [
    ["references.coax_vswr_bands_filled", { rows: 4, kept: 1, missing: 0, dry_run: false }],
    ["references.coax_names_imported", { cables_changed: 1, aliases_added: 2, aliases_removed: 0, full_names_changed: 1, aliases: 3, refused: 0, dry_run: false }],
    ["identity.login_succeeded", { client_key: "client:12ca" }],
    ["identity.user_created", { login: "a", email: "a@b.c", name: "Иванов", department: "Склад", role: "r", access_level: "storekeeper", site: "ЦАР", pin: "назначен", site_master: true, shop_worker: false }],
    ["identity.user_access_saved", { login: "a", changes: JSON.stringify({ warehouse: ["", "view"] }) }],
    ["grn.quick_accepted", { assigned: 2, errors: 0 }],
    ["purchasing.rfq_created", { number: "Р-1", lines: 2, suppliers: 3, declined: 0 }],
    ["production.marking_profile_created", { equipment_id: "x", name: "Профиль", copy_from: "y", width_mm: 40, height_mm: 20 }],
    ["production.instrument_registered", { source: "склад", legacy_unit_id: "1", before: {}, after: {}, inventory_number: "СИ-1", kind: "ВАЦ", category: "К", parent_id: "p", quantity: 1, warehouse_grn: "ГРН", warehouse_writeoff_id: "w" }],
    ["shipping.addressee_set", { project: "708К.4", fields: ["carrier"], before_carrier: "СДЭК", after_carrier: "ПЭК" }],
    ["shipping.pack_permission_changed", { project: "708К.4", item_index: 1, before: "нет", quantity: 2, version: 2, shipment: "ОТ-1", shipment_id: "i" }],
    ["techcards.operation_template_created", { code: "ЗАКУПКА-1", name: "ЗАКУПКА-1 | Закупка провода", template: "шаблон-1" }],
    ["techcards.scheme_corrected", { project: "1", item_index: 1, card_id: "c", revision: 2, mode: "ручной", ops: 4, auto_route: "а", final_route: "б", changes: "{}" }],
    ["receiving.inspected", { legacy_id: "1", from_status: "а", to_status: "б", verdict: "принято", grn: "ГРН", grn_id: "i", grn_category: "к", quality_state: "ок", quality_basis: "акт", quality_version: 1, fact_quantity: 3, accepted_quantity: 3 }],
  ];
  for (const [type, details] of seeded) {
    const text = `${auditEventName(type)} ${auditDetails(details)}`;
    expect(text, type).not.toMatch(/[a-z]{3,}/);
  }
});

it("shortens a background job error to one Russian line", () => {
  expect(errorSummary("KeyError: 'recipient' Traceback (most recent call last): ...")).toBe("В задании не хватило поля «recipient»");
  expect(errorSummary("partner projects: FeedError: лента партнёра: ответ 502")).toBe("Лента партнёра: ответ 502");
  expect(errorSummary("Traceback (most recent call last):\n  File x\nhttpx.ConnectError: connection refused")).toBe("Внешний сервис не ответил");
  expect(errorSummary("boom")).toBe("Техническая ошибка выполнения задания");
  expect(errorSummary(null)).toBe("");
});

it("says which КБ kept its composition against the partner's change, and why", () => {
  expect(auditEventName("techcards.partner_change_skipped")).toBe("Изменение партнёра не применено: КБ с историей");
  expect(auditDetails({ project: "777К.2", partner: "777К.2", version: "ab", flag: "x", kbs: "КБ2 (4)", changes: "4",
    why: "КБ2: ЭТК выдана", summary: "КБ2 B1 на 1 шт: 1 → 0" }, "techcards.partner_change_skipped"))
    .toBe("проект: 777К.2 · КБ и число изменений: КБ2 (4) · почему: КБ2: ЭТК выдана · партнёр хотел: КБ2 B1 на 1 шт: 1 → 0");
});

it("says what was decided about the partner's change of a КБ", () => {
  const details = { project: "777К.2", item_index: "КБ2", partner: "777К.2", question: "5b7c1d2e-0000-4000-8000-000000000001", why: "ЭТК выдана",
    name: "Сборка 206 → Сборка 205", rows: ["B1: 1 → 0", "Z1: нет → 1"] };
  expect(auditEventName("techcards.partner_change_accepted")).toBe("Принят вариант КБ из ERP партнёра");
  expect(auditDetails(details, "techcards.partner_change_accepted"))
    .toBe("проект: 777К.2 · КБ: КБ2 · название: Сборка 206 → Сборка 205 · состав: B1: 1 → 0; Z1: нет → 1 · почему спрашивали: ЭТК выдана");
  expect(auditDetails(details, "techcards.partner_change_kept")).toContain("партнёр предлагал: B1: 1 → 0; Z1: нет → 1");
});

it("says which КБ were put back to an earlier card and why", () => {
  expect(auditEventName("techcards.kitset_kb_from_snapshot")).toBe("Название и состав КБ возвращены к прежней карточке");
  expect(auditDetails({ project: "777К.2", kbs: "КБ2", snapshot: "версия 6 от 11.12.2026", version: "8 → 9", reason: "ошибка сверки",
    summary: "КБ2 строк с количеством 0 → 2" }, "techcards.kitset_kb_from_snapshot"))
    .toBe("проект: 777К.2 · КБ: КБ2 · снимок: версия 6 от 11.12.2026 · версия карточки: 8 → 9 · причина: ошибка сверки · КБ2 строк с количеством 0 → 2");
});

it("never prints a value stored under pin, password, token, secret or hash", () => {
  expect(auditDetails({ pin: "123456", password: "Hunter2!", api_token: "abc.def", client_secret: "s3", key_hash: "ff00" }))
    .toBe("PIN: задан · пароль: изменён");
  expect(auditDetails({ pin: "", password: null })).toBe("");
});

it("reads the admin events as a sentence: old → new, who, which token", () => {
  expect(auditDetails({ source: "Склад", target: "Складской отдел", users: "2" }, "identity.department_renamed"))
    .toBe("было: Склад → стало: Складской отдел · сотрудников: 2");
  const set = { department: "Склад", head: "Сидорова Мария", previous: "" };
  expect(auditEventName("identity.department_head_set", set)).toBe("Руководитель отдела назначен");
  expect(auditDetails(set, "identity.department_head_set")).toBe("отдел: Склад · руководитель: Сидорова Мария");
  const removed = { department: "Склад", head: "", previous: "Сидорова Мария" };
  expect(auditEventName("identity.department_head_set", removed)).toBe("Руководитель отдела снят");
  expect(auditDetails(removed, "identity.department_head_set")).toBe("отдел: Склад · снят: Сидорова Мария");
  expect(auditDetails({ name: "Проверка чтения базы", scopes: "refs:read", expires_at: "2027-01-20T12:00:00+00:00" }, "identity.api_token_created"))
    .toBe("токен: Проверка чтения базы · области: Чтение базы данных · до 20.01.2027");
  expect(auditDetails({ name: "Проверка чтения базы" }, "identity.api_token_revoked")).toBe("токен: Проверка чтения базы");
  const recovered = (details: Record<string, unknown>) => auditDetails({ pc: "OTK-1", key_kind: "old_form", ...details }, "warehouse.agent_bench_key_recovered");
  expect(recovered({ key_state: "expired" })).toBe("ПК: OTK-1 · выдан ключ прежнего вида, без права стенда · прежний ключ: истёк");
  expect(recovered({ key_state: "ending", days_left: 9 })).toContain("прежний ключ: кончался (осталось дней: 9)");
  for (const key_state of ["revoked", "issuer_closed", "none", "not_arrived"]) expect(recovered({ key_state })).not.toContain(key_state);
});

it("tells «как у уровня» from «закрыт» in a person's access exceptions, and keeps «ФИО» for staff only", () => {
  const closed = JSON.stringify({ warehouse: ["", "none"] });
  const back = JSON.stringify({ warehouse: ["none", ""] });
  expect(auditDetails({ login: "a", changes: closed }, "identity.user_access_saved")).toBe("логин: a · изменения: Склад: как у уровня → закрыт");
  expect(auditDetails({ login: "a", changes: back }, "identity.user_access_saved")).toBe("логин: a · изменения: Склад: закрыт → как у уровня");
  expect(auditDetails({ name: "Иванов" }, "identity.user_created")).toBe("ФИО: Иванов");
  expect(auditDetails({ name: "ТУТ 40/20мм, черная" }, "fulfillment.line_unit_corrected")).toBe("наименование: ТУТ 40/20мм, черная");
});

it("shows an unlabeled key under «прочее» instead of dropping it, and never a secret", () => {
  expect(auditDetails({ strange_thing: "значение", quantity: 2 })).toBe("кол-во: 2 · прочее: значение");
  expect(auditDetails({ session_cookie: "abc", api_token: "x.y", new_password: "p", auth_secret: "s", token_hash: "ff00ff00" })).toBe("");
  expect(auditDetails({ cookie: "sid=1", password: "Hunter2!" })).not.toMatch(/sid|Hunter/);
});

it("maps English enum values to Russian and hides hashes", () => {
  expect(auditDetails({ quality_state: "RELEASED", status: "created", match_kind: "manual", via: "project", source: "delivery" }))
    .toBe("качество: допущено · статус: создан · как найдено: вручную · через: проект · источник: поставка");
  expect(auditDetails({ match_kind: "fuzzy-name" })).toBe("как найдено: по сходству: наименование");
  expect(auditDetails({ match_kind: "fuzzy-other_colour" })).toBe("как найдено: по сходству: другой цвет");
  expect(auditDetails({ version: "856872c13cf5…", file_name: "акт.pdf" })).toBe("файл: акт.pdf");
});

it("names the events of the later lanes in advance and the shipping sections as the access matrix does", () => {
  expect(auditEventName("techcards.project_card_deleted")).toBe("Карточка ТК удалена");
  expect(auditEventName("requests.request_updated")).toBe("Заявка исправлена");
  expect(auditEventName("requests.request_withdrawn")).toBe("Заявка отозвана");
  expect(auditEventName("purchasing.upd_scan_imported")).not.toMatch(/прочее/);
  expect(auditModule("purchasing.upd_scan_imported")).toBe("Приёмка");
  expect(auditDetails({ changes: JSON.stringify({ shipping: ["none", "view"], shipping_goods: ["", "edit"] }) }, "identity.level_access_saved"))
    .toBe("изменения: Отгрузка — данные отправок (менеджер): закрыт → просмотр; Отгрузка — складские действия: закрыт → полный");
});

it("reads an item correction as a sentence: which КБ, how many, where and why", () => {
  const shipment = { correction_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", project: "900К.2", from: "КБ7", to: "КБ5", reason: "приняли КБ5 как КБ7",
    from_grn: "FRX.26.000009", to_grn: "FRX.26.000018", quantity: "58", status: "Закрыта", boxes: [[5, "15"], [6, "15"], [7, "14"], [8, "14"]],
    lines_before: [["КБ5", "2", "2"]], lines_after: [["КБ5", "60", "60"]], removed_line: ["КБ7"], pack_raised: [["900К.2", "КБ5", "58"]] };
  expect(auditEventName("shipping.shipment_item_corrected")).toBe("Отправка: позиция исправлена");
  expect(auditDetails(shipment, "shipping.shipment_item_corrected")).toBe("проект: 900К.2 · КБ7 → КБ5, 58 · короба: 5 — 15, 6 — 15, 7 — 14, 8 — 14"
    + " · ушла строка: КБ7 · новый ГРН: FRX.26.000018 (был FRX.26.000009) · причина: приняли КБ5 как КБ7");
  expect(auditDetails({ ...shipment, boxes: [], removed_line: undefined, shipments: [["PL900К.2-1", "58"]], goods: ["a", "b"], on_stock: "0" }, "shipping.item_corrected"))
    .toBe("проект: 900К.2 · КБ7 → КБ5, 58 · отправки: PL900К.2-1 — 58 · новый ГРН: FRX.26.000018 (был FRX.26.000009) · причина: приняли КБ5 как КБ7");
  expect(auditModule("shipping.item_correction_undone")).toBe("Отгрузка");
  // Отмена: какой ГРН вернулся, а не «новый ГРН» ещё раз.
  for (const event of ["shipping.item_correction_undone", "shipping.shipment_item_correction_undone"]) {
    expect(auditDetails({ ...shipment, boxes: [], removed_line: undefined, reason: "выбрали не ту КБ" }, event))
      .toBe("проект: 900К.2 · КБ7 → КБ5, 58 · ГРН снова: FRX.26.000009 (акт FRX.26.000018 снят) · причина: выбрали не ту КБ");
  }
});

it("reads what was decided about a check of the VNA: the piece taken once more and why, what a new check left behind", () => {
  expect(auditEventName("production.vna_check_repeat_asked")).toBe("Повтор меры в проверке ВАЦ");
  const asked = { session_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", check_id: "15e010b2-8450-4147-adc7-afc26e99b98b", piece: "КЗ розетка, 6650F27-DF, порт 1",
    out: ["КЗ п.1 — Δ отражения 0,8 дБ при пределе 0,61 дБ"], reason: "не затянул ключом" };
  expect(auditDetails(asked, "production.vna_check_repeat_asked"))
    .toBe("мера: КЗ розетка, 6650F27-DF, порт 1 · вне допуска: КЗ п.1 — Δ отражения 0,8 дБ при пределе 0,61 дБ · причина: не затянул ключом");
  const left = { session_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", check_id: "15e010b2-8450-4147-adc7-afc26e99b98b", made: 7 };
  expect(auditEventName("production.vna_check_abandoned")).toBe("Начатая проверка ВАЦ прервана");
  const said = (details: object) => auditDetails({ ...left, ...details }, "production.vna_check_abandoned");
  expect(said({ out: ["ХХ п.1 — Δ отражения 0,8 дБ при пределе 0,61 дБ", "СН п.1 — |Г| 0,5 при пределе 0,25"] }))
    .toBe("ежемесячная · снято подключений: 7 · вне допуска: ХХ п.1 — Δ отражения 0,8 дБ при пределе 0,61 дБ; СН п.1 — |Г| 0,5 при пределе 0,25 · начата новая");
  const last_at = new Date(2026, 11, 23, 14, 5).toISOString();   // проверку могли бросить задолго до новой, в закрытом сеансе
  expect(said({ last_at, operator: "Петрова К.", out: [] }))
    .toBe("ежемесячная · снято подключений: 7, последнее 23.12.2026 14:05 · всё снятое в допуске · проводил: Петрова К. · начата новая");
  const other = "19c2a3f0-1b1e-4a37-9d2c-5a3c8f0b7e11";   // начата ли новая в том же сеансе; прежние события этого не говорят
  expect(said({ out: [], new_session_id: left.session_id })).toBe("ежемесячная · снято подключений: 7 · всё снятое в допуске · начата новая");
  expect(said({ out: [], new_session_id: other })).toBe("ежемесячная · снято подключений: 7 · всё снятое в допуске · новая начата в другом сеансе");
  // Не новая проверка, а новая калибровка: сама проверка продолжится. Не снято ничего — и о допуске сказать нечего.
  expect(said({ out: [], because: "calibration", calibration_id: other })).toBe("ежемесячная · снято подключений: 7 · всё снятое в допуске · калибровка закончилась: проверка пойдёт с первого подключения");
  expect(said({ out: [], made: 0, because: "calibration" })).toBe("ежемесячная · снято подключений: 0 · калибровка закончилась: проверка пойдёт с первого подключения");
  expect(said({ kind: "weekly", made: 0, new_session_id: left.session_id })).toBe("еженедельная · снято подключений: 0 · начата новая");
  // Съёмку кривой с допуском не сравнивают: говорят, сколько снято и насколько второе подключение отличалось от первого.
  const curve = { kind: "reference", made: 2, new_session_id: left.session_id, seen: ["подключение 2 — отличие от первого: КСВН 0,003 при U 0,016, S21 0,01 дБ при U 0,1 дБ"] };
  expect(said(curve)).toBe("съёмка эталонной кривой · снято подключений: 2 · подключение 2 — отличие от первого: КСВН 0,003 при U 0,016, S21 0,01 дБ при U 0,1 дБ · начата новая");
  expect(said({ ...curve, made: 1, seen: [] })).toBe("съёмка эталонной кривой · снято подключений: 1 · начата новая");
});

it("reads who has cleared the cables of the VNA after a check, and of what", () => {
  expect(auditEventName("production.vna_check_piece_removed")).toBe("Кабели ВАЦ освобождены после проверки");
  expect(auditDetails({ session_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", check_id: "15e010b2-8450-4147-adc7-afc26e99b98b", piece: "мера КЗ розетка 6650F27-DF", calibration_id: "15e010b2-8450-4147-adc7-afc26e99b98b", steps: 27 },
    "production.vna_check_piece_removed")).toBe("снято: мера КЗ розетка 6650F27-DF");
});

it("reads the positions of a kit request renamed by the composition: было → стало", () => {
  expect(auditEventName("fulfillment.positions_renamed")).toBe("Позиции заявки переименованы по составу");
  expect(auditDetails({
    number: "REQ.26.0000142", positions: ["НВ-4 0,08 красный: «Провод красный» → «UL1061 28awg красный»", "НВ-4 0,08 синий: «Провод синий» → «UL1061 28awg синий»"],
    reason: "правка состава проекта",
  }, "fulfillment.positions_renamed")).toBe("REQ.26.0000142 · НВ-4 0,08 красный: «Провод красный» → «UL1061 28awg красный»; "
    + "НВ-4 0,08 синий: «Провод синий» → «UL1061 28awg синий» · причина: правка состава проекта");
});

it("reads the reference value correction from a maintenance script", () => {
  expect(auditEventName("references.tech_record_value_corrected")).toBe("Значение справочника исправлено по документу производителя");
  expect(auditModule("references.tech_record_value_corrected")).toBe("Справочники");
  expect(auditDetails({ record_id: "15a1ac70-e92c-4a5f-ad12-4a14d7ee5138", tab: "ter", article: "0436450200", field: "terMaxWire", old: "0.5", new: "0.35", reason: "Каталог Molex, стр. 12" }, "references.tech_record_value_corrected"))
    .toBe("артикул: 0436450200 · поле: terMaxWire · было: 0,5 → стало: 0,35 · источник: Каталог Molex, стр. 12");
});

it("reads «Списать остаток доработки» of a box reject with every detail labelled", () => {
  expect(auditEventName("production.qc_rework_rest_scrapped")).toBe("Остаток доработки брака коробки ОТК списан");
  expect(auditDetails({
    defect_number: "Б-000012-3", box: "712К.2·КБ1·221226·07·3", scrapped: 2,
    serial_ids: ["15e010b2-8450-4147-adc7-afc26e99b98b"], reason: "Оплавлен диэлектрик",
    before_disposition: "Доработка", before_act_reference: "Акт 21.12-1",
  }, "production.qc_rework_rest_scrapped")).toBe(
    "брак №: Б-000012-3 · коробка: 712К.2·КБ1·221226·07·3 · списано, шт: 2 · причина: Оплавлен диэлектрик · "
    + "решение было: Доработка · акт был: Акт 21.12-1");
});

it("reads the return of box-reject rework and a replaced box-reject decision with every detail labelled", () => {
  expect(auditEventName("production.qc_rework_handed_in")).toBe("Сдано после доработки брака коробки ОТК");
  expect(auditDetails({
    defect_number: "Б-000012-3", box: "730К.1·КБ1·221226·М01·2", task_number: "ПЗ-0007",
    numbers: ["FRX.730К.1.КБ1.4"], handed: 1, rest: 1,
    box_id: "15e010b2-8450-4147-adc7-afc26e99b98b", serial_ids: ["15e010b2-8450-4147-adc7-afc26e99b98b"],
  }, "production.qc_rework_handed_in")).toBe(
    "брак №: Б-000012-3 · коробка: 730К.1·КБ1·221226·М01·2 · задание: ПЗ-0007 · номера: FRX.730К.1.КБ1.4 · "
    + "сдано, шт: 1 · осталось на доработке, шт: 1");
  expect(auditEventName("production.qc_rejection_replaced")).toBe("Решение по браку коробки ОТК исправлено");
  expect(auditDetails({
    defect_number: "Б-000012-3", box: "730К.1·КБ1·221226·07·1", before_disposition: "Доработка",
    before_act_reference: "Акт 22.12-1", before_decided_by: "Мастер", before_decided_at: "22.12.2026 10:00",
    disposition: "Использовать как есть", act_reference: "Акт 22.12-9", pieces: 2,
    concession_box: "730К.1·КБ1·221226·М01·3", serial_ids: ["15e010b2-8450-4147-adc7-afc26e99b98b"],
  }, "production.qc_rejection_replaced")).toBe(
    "брак №: Б-000012-3 · коробка: 730К.1·КБ1·221226·07·1 · решение было: Доработка · акт был: Акт 22.12-1 · "
    + "решил: Мастер · решено было: 22.12.2026 10:00 · решение: Использовать как есть · акт: Акт 22.12-9 · "
    + "штук: 2 · коробка допуска: 730К.1·КБ1·221226·М01·3");
  expect(auditDetails({ number: "000123-4", accepted: 2, rejected: 0, concession: "Б-000012-3" }, "production.qc_accepted"))
    .toBe("№: 000123-4 · принято: 2 · отклонено: 0 · допуск по браку: Б-000012-3");
  expect(auditDetails({ number: "000124-2", accepted: 1, rejected: 0, after_rework: true }, "production.qc_accepted"))
    .toBe("№: 000124-2 · принято: 1 · отклонено: 0 · после доработки: да");
  expect(auditEventName("production.qc_rework_hand_in_cancelled")).toBe("Сдача после доработки брака коробки ОТК отменена");
  expect(auditDetails({
    defect_number: "Б-000012-3", box: "730К.1·КБ1·221226·М01·2", task_number: "ПЗ-0007", numbers: ["FRX.730К.1.КБ1.4"],
    pieces: 1, operator: "Иванов", handed_in_at: "22.12.2026 10:00", reason: "Сдал не те штуки",
    box_id: "15e010b2-8450-4147-adc7-afc26e99b98b", serial_ids: ["15e010b2-8450-4147-adc7-afc26e99b98b"],
  }, "production.qc_rework_hand_in_cancelled")).toBe(
    "брак №: Б-000012-3 · коробка: 730К.1·КБ1·221226·М01·2 · задание: ПЗ-0007 · номера: FRX.730К.1.КБ1.4 · штук: 1 · "
    + "монтажник: Иванов · сдано: 22.12.2026 10:00 · причина: Сдал не те штуки");
});

it("«В архив» of a base record names the table in Russian, the record and the reason", () => {
  expect(auditDetails({ record_id: "a1b2c3d4-0000-0000-0000-000000000001", tab: "prov", display_text: "ПВАМ 0,50 синий", reason: "дубль" },
    "references.record_archived")).toBe("таблица: Монтажные провода · запись: ПВАМ 0,50 синий · причина: дубль");
  // загрузка назвала архивные строки, которые записала вместе со своими
  expect(auditDetails({ schema_version: 14, records: 2, terminals_unrefreshed: ["430300001"], terminals_not_added: ["НВИ 1.5-3", "НВИ 2.5-4"] }, "references.tech_snapshot_replaced"))
    .toBe("версия схемы: 14 · записей: 2 · терминалы остались прежними, строка листа пропущена: 430300001 · терминалы не добавлены: НВИ 1.5-3, НВИ 2.5-4");
  expect(auditDetails({ archived_rows: ["S-111F · RG-8", "ПВАМ 0,50 · синий"] }, "references.table_imported"))
    .toBe("строки в архиве: S-111F · RG-8, ПВАМ 0,50 · синий");
  expect(auditDetails({ tab: "ter", display_text: "SXH-001T", reason: "нужна", brought_up_to_date: ["terStep"] }, "references.record_restored"))
    .toBe("таблица: Терминалы · запись: SXH-001T · причина: нужна · обновлено из действующей строки: Шаг");
});

it("reads the removal of the marking printer's consumables from a kit and its undo", () => {
  expect(auditEventName("fulfillment.marks_removed")).toBe("Из комплекта убран расходник маркиратора");
  expect(auditDetails({
    status: "Новая", removed: ["Маркировка 2/1мм · 40 шт"], run_id: "15e010b2-8450-4147-adc7-afc26e99b98b",
    undo_data: { version: 3, shortfall_note: null, lines: [{ place: 1, name: "Маркировка 2/1мм" }] },
  }, "fulfillment.marks_removed")).toBe("статус: Новая · убрано: Маркировка 2/1мм · 40 шт");
  expect(auditEventName("fulfillment.marks_restored")).toBe("Расходник маркиратора возвращён в комплект");
  expect(auditDetails({ status: "Новая", restored: ["Маркировка 2/1мм · 40 шт"] }, "fulfillment.marks_restored"))
    .toBe("статус: Новая · возвращено: Маркировка 2/1мм · 40 шт");
});

it("the storekeeper's answer about a doubtful УПД quantity is a phrase in both events", () => {
  const typed = { read: "250", answer: "введено 205", accepted: "205" };
  const said = (reading: unknown) => auditDetails({ label_error: "", reading }, "grn.receipt_accepted");
  expect(said(typed)).toBe("прочитано 250, принято 205");
  expect(said({ read: "250", answer: "подтверждено", accepted: "250" })).toBe("прочитано 250, подтверждено");
  expect(said({ read: "10", answer: "подтверждено", accepted: "8" })).toBe("прочитано 10, подтверждено, принято 8");
  expect(said({ read: "250", answer: "введено 10", accepted: "8.5" })).toBe("прочитано 250, введено 10, принято 8,5");
  expect(said({ read: "не прочитано", answer: "введено 3", accepted: "3" })).toBe("не прочитано, принято 3");
  const delivery = (...lines: unknown[]) => auditDetails({ document_number: "771", lines }, "receiving.delivery_accepted");
  const plain = { id: "x", legacy_id: "SM-02", status: "Принято", accepted_quantity: "6" };
  expect(delivery(plain)).not.toContain("прочитано");
  expect(delivery({ ...plain, legacy_id: "SM-01", reading: typed }, plain)).toContain("строк: 2 · SM-01: прочитано 250, принято 205");
});

it("a confirmed colour of a wire says the question, the name and the УПД line", () => {
  expect(auditDetails({ label_error: "", wire_colour: { question: "Цвет по УПД: чёрный, в наименовании — зелёный", name: "Провод зеленый", document: "Провод черный" } },
    "grn.receipt_accepted")).toBe("цвет провода: спросили «Цвет по УПД: чёрный, в наименовании — зелёный», подтверждено «Провод зеленый», в УПД «Провод черный»");
  expect(auditDetails({ document_number: "771", lines: [{ id: "x", legacy_id: "SM-01", wire_colour: { question: "в УПД — зелёный, в заказе — чёрный — проверьте цвет",
    name: "Провод черный", document: "Провод зеленый" } }, { id: "y", legacy_id: "SM-02" }] }, "receiving.delivery_accepted"))
    .toContain("SM-01: цвет провода: спросили «в УПД — зелёный, в заказе — чёрный — проверьте цвет», подтверждено «Провод черный», в УПД «Провод зеленый»");
  expect(auditDetails({ wire_colour: { question: "в УПД — НВ-4 0,20, в заказе — НВ-4 0,35 — проверьте размер", name: "Провод НВ-4 0,35", document: "Провод НВ-4 0,20" } }, "x"))
    .toBe("провод: спросили «в УПД — НВ-4 0,20, в заказе — НВ-4 0,35 — проверьте размер», подтверждено «Провод НВ-4 0,35», в УПД «Провод НВ-4 0,20»");
  expect(auditDetails({ wire_colour: { question: "Цвет по УПД: белый, в наименовании — чёрный", name: "Трубка черная", document: "Трубка белая", wire: false } }, "grn.receipt_accepted"))
    .toBe("цвет: спросили «Цвет по УПД: белый, в наименовании — чёрный», подтверждено «Трубка черная», в УПД «Трубка белая»");
});

it("names the customers directory events and their details in Russian", () => {
  expect(auditEventName("shipping.customer_created")).toBe("Заказчик заведён");
  expect(auditEventName("shipping.customer_contact_main_cleared")).toBe("Получатель заказчика больше не основной");
  expect(auditModule("shipping.customer_value_same")).toBe("Отгрузка");
  expect(auditDetails({
    customer: "ООО «Ромашка»", before_inn: "", after_inn: "7700000016", before_verified_at: "", after_verified_at: "2026-12-25T10:00:00",
    before_verified_by: "", after_verified_by: "Иванов И.",
  }, "shipping.customer_edited")).toBe(
    "заказчик: ООО «Ромашка» · ИНН было: — · ИНН стало: 7700000016 · проверил было: — · проверил стало: Иванов И.");
  expect(auditDetails({ customer: "ООО «Ромашка»", kind: "carrier", value: "сдек", decision: "added", carrier_cleared: "да" },
    "shipping.customer_value_returned")).toBe(
    "заказчик: ООО «Ромашка» · вид: ТК · значение: сдек · было решено: добавлено в справочник · ТК по умолчанию снята: да");
  expect(auditDetails({ customer: "ООО «Ромашка»", value: "г. Тула, ул. Мира, д. 1", was_main: "г. Тула, ул. Садовая, д. 2" },
    "shipping.customer_address_main_set")).toBe(
    "заказчик: ООО «Ромашка» · значение: г. Тула, ул. Мира, д. 1 · был основным: г. Тула, ул. Садовая, д. 2");
});

it("has a label for every detail key the customers directory writes", () => {
  const keys = ["name", "inn", "kpp", "comment", "default_terms", "default_carrier", "verified_by", "text", "consignee", "person", "phone"];
  const written = Object.fromEntries([...keys.flatMap((key) => [[`before_${key}`, "а"], [`after_${key}`, "б"]]),
    ...[...keys, "customer", "kind", "value", "record", "decision", "main", "was_main", "record_restored", "record_archived", "carrier_cleared",
    "source", "projects", "project", "linked", "released", "followed"]
      .map((key) => [key, "в"])]);
  expect(auditDetails(written, "shipping.customer_edited")).not.toMatch(/прочее|[a-z]_/);
});

it("shows how many cards and shipments a decision of the directory touched", () => {
  expect(auditDetails({ customer: "ООО «Ромашка»", kind: "address", value: "г. Тула", record: "г. Тула", linked: "2" }, "shipping.customer_value_added")).toBe(
    "заказчик: ООО «Ромашка» · вид: адрес · значение: г. Тула · запись справочника: г. Тула · поставлено в карточках и отправках: 2");
  expect(auditDetails({ fields: ["address_id", "contact_id", "note"] }, "shipping.head_edited")).toBe(
    "поля: адрес из справочника, получатель из справочника, примечание");
  expect(auditEventName("shipping.head_followed_record")).toBe("Отправка изменена вслед за справочником");
  expect(auditDetails({ project: "901К.1", before_phone: "+7 900 000-00-01", after_phone: "+7 900 000-00-02" }, "shipping.head_followed_record")).toBe(
    "проект: 901К.1 · телефон было: +7 900 000-00-01 · телефон стало: +7 900 000-00-02");
});

it("names a shipment left as printed when the directory changed its card", () => {
  expect(auditEventName("shipping.head_frozen")).toBe("Отправка: зафиксирована прежняя доставка");
  expect(auditDetails({ project: "901К.1", kept: "г. Тула, ул. Мира, д. 1", card_now: "г. Тула, ул. Мира, д. 100" }, "shipping.head_frozen")).toBe(
    "проект: 901К.1 · оставлено: г. Тула, ул. Мира, д. 1 · в карточке или справочнике теперь: г. Тула, ул. Мира, д. 100");
});
