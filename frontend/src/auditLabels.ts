import { formatDateTime, formatDay } from "./format";
import { viewerDay } from "./serverTime";
import { fieldTitle } from "./referenceLabels";
import { REFERENCE_TAB_GROUPS } from "./referenceTabs";

/* Системный журнал по-русски: тип события (`warehouse.written_off`) → «Списание со склада», детали без
   UUID и [object Object]. Код события виден только во всплывающей подсказке, в скрытом столбце «Объект» и в Excel (skill erp-screens §1). */

/** Раздел журнала: чип-фильтр шлёт серверу все `prefixes` (совпадение по части кода события). `chipOnly` — быстрый отбор,
    в колонке «Раздел» событие подписано своим разделом. */
export interface AuditModuleDef { label: string; prefixes: string[]; chipOnly?: boolean }

export const AUDIT_MODULES: AuditModuleDef[] = [
  { label: "Заявки", prefixes: ["request.", "requests."] },
  { label: "Закупка", prefixes: ["procurement."] },
  { label: "Запросы КП", prefixes: ["purchasing."] },
  { label: "Приёмка", prefixes: ["receiving.", "grn.", "purchasing.upd_"] },
  { label: "Склад", prefixes: ["warehouse."] },
  { label: "Комплектация и выдача", prefixes: ["fulfillment."] },
  { label: "Производство", prefixes: ["production."] },
  { label: "ОТК", prefixes: ["production.qc_", "production.defect_"] },
  { label: "Оборудование", prefixes: ["production.instrument_", "production.marking_", "production.equipment", "production.machine_", "equipment_setup."] },
  { label: "Отгрузка", prefixes: ["shipping."] },
  { label: "Техкарты", prefixes: ["techcards."] },
  { label: "Справочники", prefixes: ["references."] },
  { label: "Сотрудники и вход", prefixes: ["identity."] },
  { label: "Задачи проектов", prefixes: ["operations.", "arbiter.", "notification."] },
  { label: "Вход и выход", prefixes: ["identity.login_", "identity.logout"], chipOnly: true },
];

const EVENT_NAMES: Record<string, string> = {
  "request.created": "Заявка создана",
  "request.deleted": "Заявка удалена",
  "request.cancelled": "Заявка отменена",
  "request.sent_to_procurement": "Заявка передана в закупку",
  "request.resent_to_procurement": "Заявка повторно передана в закупку",
  "request.failed_transfer_replaced": "Несостоявшаяся передача в закупку закрыта повтором",
  "requests.reorder_requested": "Запрошена дозакупка",

  "procurement.created": "Позиция в листе закупки",
  "procurement.line_deleted": "Позиция закупки удалена",
  "procurement.note_saved": "Комментарий закупщика",
  "procurement.expected_arrival_set": "Ожидаемая дата изменена",
  "procurement.actual_arrival": "Фактическая дата прихода",
  "receiving.expected_arrival_copied": "Ожидаемая дата передана в приёмку",
  "procurement.taken_in_work": "Взято в работу",
  "procurement.autofilled": "Заполнено автоматически",
  "procurement.facts_saved": "Данные поставки сохранены",
  "procurement.kp_saved": "КП сохранено",
  "procurement.money_saved": "Суммы сохранены",
  "procurement.supplier_request_sent": "Запрос поставщику отправлен",
  "procurement.requested": "Запрошено у поставщика",
  "procurement.approval_requested": "Запрошено согласование",
  "procurement.approved": "Согласовано",
  "procurement.invoice_recorded": "Счёт внесён",
  "procurement.invoice_file_uploaded": "Файл счёта загружен",
  "procurement.invoice_replaced": "Счёт заменён",
  "procurement.paid": "Оплачено",
  "procurement.rate_reconciled": "Курс сверен",
  "procurement.receipt_stage": "Стадия поставки",
  "procurement.replacement_set": "Замена позиции",
  "procurement.split": "Позиция разделена",
  "procurement.cancelled": "Закупка отменена",
  "procurement.traceability_saved": "Прослеживаемость сохранена",
  "procurement.backorder_requested": "Запрошен недопоставленный остаток",
  "procurement.backorder_created": "Создан недопоставленный остаток",
  "procurement.backorder_confirmed": "Недопоставка подтверждена",
  "procurement.backorder_cancelled": "Недопоставка отменена",

  "receiving.expected": "Ожидается поставка",
  "receiving.unpacked": "Поставка распакована",
  "receiving.document_attached": "Внесён УПД",
  "receiving.inspected": "Входной контроль",
  "receiving.auto_quarantined": "В карантин автоматически",
  "receiving.file_attached": "Документ приложен",
  "receiving.placed": "Размещено на складе",
  "receiving.sent_to_warehouse": "Передано на склад",
  "receiving.returned_to_supplier": "Возврат поставщику",
  "receiving.vk_archived": "Акт ВК в архив",
  "receiving.vk_revision_opened": "Новая ревизия ВК",

  "warehouse.received": "Приход на склад",
  "warehouse.manually_received": "Внесено на склад вручную",
  "warehouse.written_off": "Списание со склада",
  "warehouse.writeoff_returned": "Возврат на склад",
  "warehouse.moved": "Перемещение",
  "warehouse.transferred": "Передача на другой склад",
  "warehouse.location_moved": "Место перенесено",
  "warehouse.location_corrected": "Место исправлено",
  "warehouse.row_edited": "Строка склада исправлена",
  "warehouse.identity_edited": "Наименование исправлено",
  "warehouse.item_types_saved": "Типы позиций сохранены",
  "warehouse.rack_layout_saved": "Стеллажи сохранены",
  "warehouse.returned_to_supplier": "Возврат поставщику со склада",
  "warehouse.supplier_return_requested": "Запрошен возврат поставщику",
  "warehouse.legacy_imported": "Перенос склада из Google",
  "warehouse.legacy_synced": "Догрузка склада из Google",
  "warehouse.legacy_writeoff_history": "История списаний из Google",

  "fulfillment.created": "Заявка на комплектацию",
  "fulfillment.lot_bound": "ГРН привязан",
  "fulfillment.lot_arrived": "Приход встал в комплект",
  "fulfillment.lot_unbound": "ГРН отвязан",
  "fulfillment.completed": "Укомплектовано",
  "fulfillment.ready": "Отправлено на выдачу",
  "fulfillment.issued": "КБ выдана",
  "fulfillment.returned": "Возврат из цеха",
  "fulfillment.return_completed": "Возврат принят",
  "fulfillment.closed": "Заявка закрыта",
  "fulfillment.cancelled": "Заявка отменена",
  "fulfillment.deleted": "Заявка удалена",

  "production.task_deleted": "Задание удалено",
  "production.launched": "Задание запущено",
  "production.auto_scheduled": "Автоплан",
  "production.replanned": "План пересчитан",
  "production.assigned": "Операция назначена",
  "production.share_assigned": "Доля назначена",
  "production.share_removed": "Доля снята",
  "production.work_started": "Работа начата",
  "production.work_paused": "Работа на паузе",
  "production.work_resumed": "Работа продолжена",
  "production.work_cancelled": "Работа отменена",
  "production.output_recorded": "Выработка сдана",
  "production.box_confirmed": "Коробка подтверждена",
  "production.box_corrected": "Коробка исправлена",
  "production.box_returned": "Коробка возвращена оператору",
  "production.box_handed_to_finished_goods": "Коробка сдана на склад ГП",
  "production.handed_over": "Передано дальше",
  "production.qc_accepted": "Принято ОТК",
  "production.qc_rejection_decided": "Решение по браку ОТК",
  "production.qc_rework_rest_scrapped": "Остаток доработки брака коробки ОТК списан",
  "production.qc_rework_handed_in": "Сдано после доработки брака коробки ОТК",
  "production.qc_rejection_replaced": "Решение по браку коробки ОТК исправлено",
  "production.qc_rework_hand_in_cancelled": "Сдача после доработки брака коробки ОТК отменена",
  "production.defect_decided": "Решение по браку",
  "production.instrument_registered": "Средство измерения добавлено",
  "production.instrument_serial_assigned": "Присвоен собственный номер СИ",
  "production.instrument_label_queued": "Этикетки СИ поставлены в очередь печати",
  "production.instrument_label_test_printed": "Пробная этикетка СИ из редактора шаблонов",
  "production.calendar_replaced": "Календарь цеха сохранён",
  "production.shift_zone_converted": "Часы смены переведены на новый пояс цеха",
  "production.shift_realigned": "Часы смены сдвинуты под перевод часов",
  "production.shift_zone_reverted": "Перевод часов смены отменён",
  "production.skills_replaced": "Компетенции сохранены",
  "production.stage_changed": "Смена этапа проекта",
  "production.plan_event_added": "Запись в журнале проекта",
  "production.plan_events_deleted": "Журнал проекта удалён",
  "production.plan_projects_replaced": "Проекты плана обновлены",
  "production.cancelled": "Задание отменено",
  "production.restored": "Задание восстановлено",
  "production.cutting_queue_done": "Готово в очереди резки",
  "production.factory_numbers_issued": "Заводские номера выданы",
  "production.instrument_file_uploaded": "Файл средства измерения загружен",
  "production.marking_binding_saved": "Привязка маркировки сохранена",
  "production.marking_profile_created": "Профиль маркировки создан",
  "production.marking_profile_saved": "Профиль маркировки сохранён",

  "shipping.created": "Отправка создана",
  "shipping.good_registered": "ГП заведена",
  "shipping.good_queued": "ГП ждёт приёмки",
  "shipping.good_accepted": "ГП принята от цеха",
  "shipping.goods_accepted_batch": "ГП принята партией",
  "shipping.pack_permission_changed": "Разрешение на упаковку изменено",
  "shipping.accept_rolled_back": "Отгрузка: откат приёмки",
  "shipping.good_dropped": "ГП убрана",
  "shipping.good_reordered": "ГП переупорядочена",
  "shipping.picked": "Отобрано в отправку",
  "shipping.pieces_added": "Добавлено в упакованную отправку",
  "shipping.merged_in": "Отправка объединена с другой",
  "shipping.merged": "Отправка влита в другую",
  "shipping.stock_lot_transferred": "Партия без заказа передана в КБ",
  "shipping.unpicked": "Убрано из отправки",
  "shipping.packed": "Упаковано",
  "shipping.boxes_laid_out": "Разложено по коробам",
  "shipping.documents_updated": "Отгрузочные документы",
  "shipping.upd_attached": "УПД приложен",
  "shipping.addressee_set": "Адрес отгрузки",
  "shipping.addressee_remembered": "Адрес запомнен",
  "shipping.head_edited": "Отправка исправлена",
  "shipping.head_followed_project": "Отправка взяла данные проекта",
  "shipping.requested_changed": "Заказано изменено",
  "shipping.shipped": "Отгружено",
  "shipping.shipped_with_gaps": "Отгружено без данных",
  "shipping.no_upd_approved": "Разрешена отгрузка без УПД",
  "shipping.shipped_before_erp": "Отгружено до ERP",
  "shipping.closed": "Отправка закрыта",
  "shipping.cancelled": "Отправка отменена",

  "techcards.project_created": "Открыт генератор ТК",
  "techcards.project_auto_built": "ТК собрана генератором",
  "techcards.project_rebuilt": "ТК пересобрана",
  "techcards.scheme_corrected": "Схема ТК исправлена",
  "techcards.project_imported": "ТК перенесена",
  "techcards.project_issued": "ЭТК выдана",
  "techcards.project_draft_discarded": "Черновик ТК удалён",
  "techcards.operation_edited": "Операция ТК исправлена",
  "techcards.operation_returned": "Операция ТК возвращена к шаблону",
  "techcards.operation_record_edited": "Строка БД.ОП исправлена",
  "techcards.harness_component_created": "Шаблон компонента создан",
  "techcards.harness_component_published": "Опубликована версия шаблона",
  "techcards.operation_library_replaced": "Библиотека операций обновлена",
  "techcards.operation_library_loaded": "Библиотека операций загружена",
  "techcards.template_sheet_saved": "Шаблон-лист сохранён",
  "techcards.template_sheet_deleted": "Шаблон-лист удалён",
  "techcards.erp_templates_seeded": "Шаблоны ERP загружены",
  "techcards.kitset_loaded": "Проект загружен из расчёта",
  "techcards.kitset_deleted": "Проект удалён",
  "techcards.kitset_document_added": "КД приложена",
  "techcards.kitset_document_removed": "КД убрана",
  "techcards.kitset_harness_saved": "Чертёж жгута сохранён",
  "techcards.kitset_harness_imported": "Чертёж жгута загружен из TECHMAP-GRAPHER",
  "techcards.kitset_harness_unlinked": "Чертёж жгута отвязан",
  "techcards.kitset_harness_restored": "Чертёж жгута возвращён",
  "techcards.kitset_harness_deleted": "Отвязанный чертёж жгута удалён",

  "references.tech_snapshot_replaced": "Снимок базы данных обновлён",
  "references.tech_record_created": "Запись базы данных добавлена",
  "references.tech_record_edited": "Запись базы данных исправлена",
  "references.maps_replaced": "Карты соответствий сохранены",
  "references.supplier_learned": "Поставщик запомнен",
  "references.coax_cards_imported": "Карточки коаксиальных кабелей загружены",
  "references.coax_corrections_applied": "Поправки коаксиальной базы применены",
  "references.coax_generic_connectors_loaded": "Типовые коаксиальные разъёмы загружены",
  "references.coax_names_imported": "Названия коаксиальных кабелей загружены",
  "references.coax_vswr_bands_filled": "КСВН по диапазонам заполнен",
  "references.hookup_wires_structured": "Монтажные провода разобраны по полям",

  "purchasing.rfq_created": "Запрос КП создан",
  "purchasing.quote_added": "КП внесено",
  "purchasing.decision_made": "Решение по запросу КП",
  "purchasing.supplier_quick_added": "Поставщик добавлен из запроса КП",

  "grn.quick_acceptance": "Быстрая приёмка: запрос",
  "grn.quick_accepted": "Быстрая приёмка ГРН",
  "receiving.command": "Команда приёмки",

  "identity.login_succeeded": "Вход",
  "identity.login_failed": "Неудачный вход",
  "identity.login_rate_limited": "Вход заблокирован на время",
  "identity.logout": "Выход",
  "identity.own_password_changed": "Пароль изменён",
  "identity.pin_revealed": "PIN показан",
  "identity.user_created": "Сотрудник заведён",
  "identity.user_updated": "Сотрудник исправлен",
  "identity.user_deactivated": "Сотрудник отключён",
  "identity.user_deleted": "Сотрудник удалён",
  "identity.departments_saved": "Отделы сохранены",
  "identity.department_renamed": "Отдел переименован",
  "identity.department_head_set": "Руководитель отдела назначен",
  "identity.role_access_saved": "Доступы ролей сохранены",
  "identity.level_access_saved": "Доступы уровней сохранены",
  "identity.access_levels_migrated": "Роли переведены в уровни доступа",
  "identity.dormant_access_archived": "Исключения прежней роли с полным доступом убраны в архив",
  "identity.level_view_defaults_seeded": "Уровням открыт просмотр склада, закупки и приёмки",
  "identity.user_access_saved": "Исключения доступа сохранены",
  "identity.admin_mode_on": "Режим администратора включён",
  "identity.admin_mode_off": "Режим администратора выключен",
  "identity.view_as_on": "Просмотр от лица сотрудника начат",
  "identity.view_as_off": "Просмотр от лица сотрудника закончен",
  "identity.login_lock_released": "Блокировка входа снята",
  "identity.api_token_created": "Ключ API создан",
  "identity.api_token_revoked": "Ключ API отозван",
  "identity.approval_pin_set": "PIN подтверждения задан",
  "identity.approval_pin_changed": "PIN подтверждения изменён",
  "identity.approval_pin_reset": "PIN подтверждения сброшен",
  // Остальные события модулей (аудит 08.12: в журнале не должно быть латиницы вместо названия).
  "fulfillment.issued_partial": "КБ выдана частично",
  "fulfillment.issued_portion": "Выдана порция",
  "fulfillment.kit_reserve_held": "Резерв комплекта удержан",
  "fulfillment.kit_reserve_released": "Резерв комплекта снят",
  "fulfillment.kit_reserve_returned": "Резерв комплекта возвращён",
  "fulfillment.kit_reserve_taken": "Резерв комплекта взят",
  "fulfillment.line_unit_corrected": "Единица строки комплекта исправлена",
  "fulfillment.off_book_marked": "Отмечено выданным вне учёта",
  "fulfillment.over_report_confirmed": "Приёмка сверх сданного подтверждена",
  "fulfillment.remainder_closed": "Остаток комплекта закрыт",
  "fulfillment.positions_renamed": "Позиции заявки переименованы по составу",
  "fulfillment.resized_to_run": "Комплект подогнан под тираж",
  "fulfillment.returned_to_kitting": "Возвращено в комплектацию",
  "fulfillment.returned_to_stock": "Возвращено на склад",
  "grn.material_owner_created": "Владелец материала заведён",
  "grn.receipt_accepted": "Приход ГРН принят",
  "procurement.actual_arrival_set": "Фактическая дата прихода внесена",
  "procurement.datasheet_saved": "Документация позиции сохранена",
  "procurement.document_file_uploaded": "Документ закупки загружен",
  "procurement.fact_price_saved": "Фактическая цена сохранена",
  "procurement.split_quantity": "Количество позиции разделено",
  "procurement.stock_cover_bound": "Позиция закрыта складом",
  "procurement.stock_cover_released": "Покрытие складом снято",
  "procurement.stock_cover_returned_by_kit": "Покрытие складом возвращено комплектом",
  "procurement.stock_cover_taken_by_kit": "Покрытие складом занято комплектом",
  "procurement.stock_covered": "Потребность закрыта складом",
  "production.autoplan_applied": "Автоплан применён",
  "production.board_assigned": "Назначено на доске",
  "production.board_moved": "Перенесено на доске",
  "production.board_restored": "Доска восстановлена",
  "production.delivered": "Передано на участок",
  "production.delivery_cancelled": "Передача отменена",
  "production.done": "Задание выполнено",
  "production.downtime_ended": "Простой закончен",
  "production.downtime_started": "Простой начат",
  "production.equipment_released": "Оборудование освобождено",
  "production.factory_numbers_deferred": "Заводские номера отложены",
  "production.flow_updated": "Маршрут обновлён",
  "production.instrument_file_deleted": "Файл средства измерения удалён",
  "production.instrument_mating_added": "Ответная часть добавлена к СИ",
  "production.instrument_reference_curve_set": "Эталонная кривая СИ задана",
  "production.instrument_returned_to_stock": "СИ возвращено на склад",
  "production.instrument_updated": "Средство измерения исправлено",
  "production.kb_progress_changed": "Ход КБ изменён",
  "production.leave_absences_synced": "Отсутствия по отпускам обновлены",
  "production.machine_bound": "Станок привязан",
  "production.machine_rebound": "Токен агента станка заменён",
  "production.machine_channel": "Обмен агента станка с сервером изменился",
  "production.machine_etk_corrected": "ЭТК станка исправлена",
  "production.machine_norm_accepted": "Норма станка принята",
  "production.manual_job_counted": "Ручная работа учтена",
  "production.manual_job_finished": "Ручная работа завершена",
  "production.marking_printer_cleared": "Принтер маркировки отвязан",
  "production.marks_issued": "Метки выданы",
  "production.marks_released": "Метки сняты",
  "production.norms_refreshed": "Нормы пересчитаны",
  "production.output_entered": "Выработка внесена",
  "production.passport_reissued": "Паспорт выдан заново",
  "production.qc_item_accepted_by_batch": "Изделие принято ОТК по партии",
  "production.qc_item_accepted_by_sample": "Изделие принято ОТК по выборке",
  "production.qc_item_checked": "Изделие проверено ОТК",
  "production.qc_item_decided": "Решение ОТК по изделию",
  "production.qc_auto_accept_skipped": "Автоприёмка по замеру не выполнена: ЭТК не прочитана",
  "production.qc_item_disposed": "Изделие списано по решению ОТК",
  "production.qc_item_rework_done": "Доработка по ОТК выполнена",
  "production.qc_norm_refreshed": "Норма ОТК обновлена",
  "production.restructured": "Структура задания изменена",
  "production.rf_interfaces_updated": "Интерфейсы ВЧ-комплекта обновлены",
  "production.rf_kit_activated": "ВЧ-комплект включён в работу",
  "production.rf_kit_revision_saved": "Ревизия ВЧ-комплекта сохранена",
  "production.rf_kit_standard_registered": "Стандарт ВЧ-комплекта внесён",
  "production.rf_norm_assigned": "Норма ВЧ назначена",
  "production.vna_adhoc_border_decided": "Решение по границе КСВН (разовое)",
  "production.vna_adhoc_factory_number_set": "Заводской № своей сборки (ВАЦ)",
  "production.vna_adhoc_passport_issued": "Паспорт своей сборки выдан (ВАЦ)",
  "production.vna_bench_capture_refused": "Снимок стенда КСВН отклонён",
  "production.vna_bench_remeasure": "Повторное измерение на стенде КСВН",
  "production.vna_bench_restored_locally": "Стенд КСВН восстановлен на месте",
  "production.vna_check_recorded": "Проверка КСВН записана",
  "production.vna_check_annulled": "Непройденная проверка ВАЦ аннулирована",
  "production.vna_check_repeat_asked": "Повтор меры в проверке ВАЦ",
  "production.vna_check_abandoned": "Начатая проверка ВАЦ прервана",
  "production.vna_check_piece_removed": "Кабели ВАЦ освобождены после проверки",
  "production.vna_port_cables_stated": "Указано, какие кабели и переходы стоят на портах ВАЦ",
  "production.vna_control_adapter_appointed": "Назначен контрольный переход ВАЦ",
  "production.vna_reference_curve_approved": "Утверждена эталонная кривая ВАЦ",
  "production.vna_screen_shown": "Экран КСВН показан",
  "production.vswr_border_decided": "Решение по границе КСВН",
  "production.vswr_pass_confirmed": "КСВН подтверждён",
  "production.vswr_recorded": "КСВН записан",
  "purchasing.decision_undone": "Решение по запросу КП отменено",
  "purchasing.invoice_status_from_procurement": "Состояние счёта взято из закупки",
  "purchasing.invoice_upload_attached": "Счёт приложен к закупке",
  "purchasing.order_facts_saved": "Данные заказа сохранены",
  "purchasing.quote_deleted": "КП удалено",
  "purchasing.rfq_closed": "Запрос КП закрыт",
  "purchasing.rfq_line_split": "Строка запроса КП разделена",
  "purchasing.rfq_lines_withdrawn": "Строки запроса КП сняты",
  "purchasing.rfq_supplier_lines": "Строки запроса поставщику",
  "purchasing.roller_buyer_imported": "Закупки перенесены из Roller_Buyer",
  "purchasing.settings_changed": "Настройки закупок изменены",
  "purchasing.supplier_created": "Поставщик заведён",
  "purchasing.suppliers_imported": "Поставщики загружены",
  "purchasing.upd_edo_imported": "УПД из ЭДО загружены",
  "purchasing.upd_invoice_decided": "Решение по счёту УПД",
  "purchasing.upd_supplier_set": "Поставщик УПД назначен",
  "receiving.delivery_accepted": "Поставка принята",
  "references.cable_series_inherited": "Серия кабеля унаследована",
  "references.coax_vocabulary_applied": "Словарь коаксиальной базы применён",
  "references.column_added": "Колонка добавлена",
  "references.column_removed": "Колонка убрана",
  "references.column_view_saved": "Набор колонок сохранён",
  "references.covering_group_set": "Группа покрытия задана",
  "references.equipment_cleanup": "Оборудование: наведён порядок",
  "references.equipment_model_set": "Модель оборудования задана",
  "references.equipment_reclassified": "Оборудование переклассифицировано",
  "references.equipment_removed": "Оборудование убрано",
  "references.equipment_retyped": "Тип оборудования изменён",
  "references.equipment_role_set": "Роль оборудования задана",
  "references.equipment_screen_group_set": "Группа оборудования на экране задана",
  "references.equipment_serves_set": "Обслуживаемое оборудование задано",
  "references.equipment_setup_by": "Наладчик оборудования назначен",
  "references.equipment_shown": "Оборудование показано на экране",
  "references.hookup_wire_saved": "Монтажный провод сохранён",
  "references.hookup_wires_imported": "Монтажные провода загружены",
  "references.operation_repointed": "Операция перенаправлена",
  "references.record_deleted": "Запись базы данных удалена",
  "references.record_archived": "Запись базы данных перенесена в архив",
  "references.record_restored": "Запись базы данных возвращена из архива",
  "references.record_moved": "Запись базы данных перенесена",
  "references.table_imported": "Таблица базы данных загружена",
  "references.wire_gauge_deleted": "Сечение провода удалено",
  "references.wire_gauge_saved": "Сечение провода сохранено",
  "references.wire_standard_factory_moved": "Завод провода по стандарту перенесён",
  "references.wire_standard_makers_split": "Изготовители провода по стандарту разделены",
  "request.composition_refreshed": "Состав заявки обновлён",
  "shipping.addressee_upd_stored": "Адрес из УПД запомнен",
  "shipping.dn_issued": "Выдана накладная DN",
  "shipping.history_corrected": "История отгрузки исправлена",
  "shipping.history_normalized": "История отгрузок приведена в порядок",
  "shipping.item_addressee_set": "Адрес позиции задан",
  "shipping.item_corrected": "Позиция исправлена: не то изделие",
  "shipping.item_correction_undone": "Исправление позиции отменено",
  "shipping.shipment_item_corrected": "Отправка: позиция исправлена",
  "shipping.shipment_item_correction_undone": "Отправка: исправление позиции отменено",
  "shipping.ship_rolled_back": "Отгрузка отменена",
  "shipping.stock_lot_received": "Партия без заказа принята",
  "shipping.customer_created": "Заказчик заведён",
  "shipping.customer_edited": "Заказчик исправлен",
  "shipping.customer_archived": "Заказчик убран в архив",
  "shipping.customer_restored": "Заказчик возвращён из архива",
  "shipping.customer_address_added": "Адрес заказчика добавлен",
  "shipping.customer_address_edited": "Адрес заказчика исправлен",
  "shipping.customer_address_main_set": "Адрес заказчика сделан основным",
  "shipping.customer_address_main_cleared": "Адрес заказчика больше не основной",
  "shipping.customer_address_archived": "Адрес заказчика убран в архив",
  "shipping.customer_address_restored": "Адрес заказчика возвращён из архива",
  "shipping.customer_contact_added": "Получатель заказчика добавлен",
  "shipping.customer_contact_edited": "Получатель заказчика исправлен",
  "shipping.customer_contact_main_set": "Получатель заказчика сделан основным",
  "shipping.customer_contact_main_cleared": "Получатель заказчика больше не основной",
  "shipping.customer_contact_archived": "Получатель заказчика убран в архив",
  "shipping.customer_contact_restored": "Получатель заказчика возвращён из архива",
  "shipping.customer_value_added": "Накопленное у заказчика: добавлено в справочник",
  "shipping.customer_value_same": "Накопленное у заказчика: отнесено к записи справочника",
  "shipping.customer_value_hidden": "Накопленное у заказчика: убрано",
  "shipping.customer_value_returned": "Накопленное у заказчика: снова не разобрано",
  "shipping.customer_name_added": "Название с проектов записано за заказчиком",
  "shipping.customer_name_removed": "Название с проектов снято с заказчика",
  "shipping.customer_projects_given": "Проекты отнесены к заказчику: название подходит нескольким",
  "shipping.customer_projects_returned": "Отнесение проектов к заказчику отменено",
  "shipping.customer_name_dismissed": "Название на проектах отмечено «не заказчик»",
  "shipping.customer_name_reopened": "Название снова в «Названиях без заказчика»",
  "shipping.addressee_followed_record": "Адрес отгрузки изменён вслед за справочником",
  "shipping.item_addressee_followed_record": "Адрес позиции изменён вслед за справочником",
  "shipping.head_followed_record": "Отправка изменена вслед за справочником",
  "shipping.head_frozen": "Отправка: зафиксирована прежняя доставка",
  "shipping.customer_merged": "Объединено: в эту карточку перешла вторая",
  "shipping.customer_merged_away": "Объединено: всё перешло в другую карточку, эта — в архиве",
  "shipping.head_customer_merged": "Отправка перешла к объединённому заказчику",
  "shipping.customer_project_unlinked": "Проект отвязан от заказчика: на нём другое название",
  "shipping.customer_projects_moved": "Проекты перешли к заказчику, чьё это название",
  "techcards.assembly_draft_created": "Черновик сборки создан",
  "techcards.assembly_draft_finalised": "Черновик сборки оформлен",
  "techcards.assembly_draft_lesson": "Урок по черновику сборки записан",
  "techcards.harness_route_generated": "Маршрут жгута собран",
  "techcards.harness_route_saved": "Маршрут жгута сохранён",
  "techcards.kitset_harness_checkpoint": "Контрольная точка чертежа жгута",
  "techcards.kitset_harness_revision_restored": "Ревизия чертежа жгута восстановлена",
  "techcards.kitset_partner_changed": "Состав проекта изменён из ERP партнёра",
  "techcards.partner_change_skipped": "Изменение партнёра не применено: КБ с историей",
  "techcards.partner_change_accepted": "Принят вариант КБ из ERP партнёра",
  "techcards.partner_change_kept": "Оставлен наш вариант КБ, изменение партнёра не принято",
  "techcards.kitset_kb_from_snapshot": "Название и состав КБ возвращены к прежней карточке",
  "techcards.kitset_run_changed": "Тираж проекта изменён",
  "techcards.operation_created": "Операция ТК создана",
  "techcards.operation_template_created": "Шаблон ТК создан для операции справочника",
  "references.operation_archived": "Операция перенесена в архив",
  "references.operation_restored": "Операция возвращена из архива",
  "techcards.project_auto_revised": "ТК автоматически переиздана",
  "techcards.project_renamed": "Проект переименован",
  "techcards.route_edited": "Маршрут ТК исправлен",
  "techcards.template_draft_dropped": "Черновик шаблона отброшен",
  "warehouse.kit_reserve_held": "Резерв склада под КБ удержан",
  "warehouse.kit_reserve_released": "Резерв склада под КБ снят",
  "warehouse.kit_reserve_returned_by_kit": "Резерв склада возвращён комплектом",
  "warehouse.kit_reserve_taken_by_kit": "Резерв склада взят комплектом",
  "warehouse.label_settings_saved": "Настройки этикеток сохранены",
  "warehouse.misreceipt_lot_returned": "Ошибочно принятая партия возвращена",
  "warehouse.misreceipt_lot_to_finished": "Ошибочно принятая партия переведена в готовую продукцию",
  "warehouse.misreceipt_to_finished": "Ошибочный приход переведён в готовую продукцию",
  "warehouse.misreceipt_undone": "Ошибочный приход отменён",
  "warehouse.procurement_reserve_released": "Резерв под закупку снят",
  "warehouse.procurement_reserve_returned_by_kit": "Резерв под закупку возвращён комплектом",
  "warehouse.procurement_reserve_taken_by_kit": "Резерв под закупку взят комплектом",
  "warehouse.receipt_created": "Приход создан",
  "warehouse.receipt_edited": "Приход исправлен",
  "warehouse.reserved_for_procurement": "Зарезервировано под закупку",
  "warehouse.upd_llm_settings_saved": "Настройки чтения УПД сохранены",
  "warehouse.agent_bench_key_recovered": "Ключ агента ПК стенда ВАЦ восстановлен",
  "warehouse.vna_identity_removed": "Опознание КСВН убрано",
  "warehouse.vna_identity_verified": "Опознание КСВН подтверждено",
  "warehouse.vna_transferred": "Измерение КСВН передано",
  // Темы очереди фоновых заданий (их показывают «Ошибки фоновых заданий» и «Фоновые процессы»).
  "procurement.autofill_requested": "Автозаполнение строки закупки",
  "notification.requested": "Уведомление",
  "arbiter.trigger": "Задача модулю по проекту",
  "operations.outbox_retried": "Фоновое задание запущено повторно",
  // Дополнено по контракту backend/tests/test_audit_event_names.py: каждый тип события из кода имеет название.
  "equipment_setup.assigned": "Наладка назначена",
  "equipment_setup.start": "Наладка начата",
  "equipment_setup.block": "Наладка остановлена",
  "equipment_setup.resume": "Наладка продолжена",
  "equipment_setup.ready": "Наладка готова",
  "equipment_setup.cancel": "Наладка отменена",
  "equipment_setup.model_seeded": "Модель наладки загружена",
  "equipment_setup.unit_override_seeded": "Исключение единицы наладки загружено",
  "equipment_setup.recipe_published": "Рецепт наладки опубликован",
  "equipment_setup.trial_recorded": "Пробная наладка записана",
  "equipment_setup.ob019_correction": "Поправка наладки ОБ.019",
  "fulfillment.absent_cleared": "Отметка «нет в наличии» снята",
  "fulfillment.absent_marked": "Отмечено «нет в наличии»",
  "fulfillment.items_taken": "Позиции взяты с полки",
  "fulfillment.off_book_cleared": "Отметка «выдано вне учёта» снята",
  "fulfillment.pick_scan_bound": "Скан отбора привязан",
  "fulfillment.pick_scan_undone": "Скан отбора отменён",
  "fulfillment.reopened": "Заявка на комплектацию открыта заново",
  "fulfillment.marks_removed": "Из комплекта убран расходник маркиратора",
  "fulfillment.marks_restored": "Расходник маркиратора возвращён в комплект",
  "identity.document_created": "Документ добавлен",
  "identity.document_version_uploaded": "Новая версия документа загружена",
  "identity.document_version_deleted": "Версия документа удалена",
  "identity.document_archived": "Документ убран в архив",
  "identity.document_restored": "Документ возвращён из архива",
  "identity.document_acknowledged": "Документ прочитан и подписан",
  "identity.leave_created": "Заявление на отпуск создано",
  "identity.leave_edited": "Заявление на отпуск исправлено",
  "identity.leave_signed": "Заявление на отпуск подписано",
  "identity.leave_approved": "Отпуск согласован руководителем",
  "identity.leave_registered": "Отпуск оформлен кадрами",
  "identity.leave_rejected": "Заявление на отпуск отклонено",
  "identity.leave_withdrawn": "Заявление на отпуск отозвано",
  "operations.project_task_closed": "Задача по проекту закрыта",
  "operations.project_task_reopened": "Задача по проекту открыта заново",
  "operations.project_task_reopened_by_rule": "Задача по проекту открыта заново по правилу",
  "procurement.rb_imported": "Закупки перенесены из Roller_Buyer (история)",
  "production.cutting_assigned": "Резка назначена",
  "production.cutting_cancelled": "Резка отменена",
  "production.cutting_downtime_start": "Простой на резке начат",
  "production.cutting_downtime_stop": "Простой на резке закончен",
  "production.cutting_etk_refreshed": "ЭТК резки обновлена",
  "production.cutting_from_existing": "Резка собрана из имеющихся заданий",
  "production.cutting_line": "Резка: сдана строка",
  "production.cutting_regrouped": "Резка перегруппирована",
  "production.cutting_revalidated": "Резка перепроверена",
  "production.cutting_split": "Резка разделена",
  "production.cutting_start": "Резка начата",
  "production.cutting_submit": "Резка сдана",
  "production.defect_rest_scrapped": "Остаток брака списан",
  "production.instrument_concession_granted": "Допуск на средство измерения дан",
  "production.instrument_concession_withdrawn": "Допуск на средство измерения снят",
  "production.instrument_renumbered": "Средству измерения присвоен новый номер",
  "production.machine_command_finished": "Команда станку выполнена",
  "production.machine_command_requested": "Команда станку отправлена",
  "production.machine_counters_reset": "Счётчики станка сброшены",
  "production.machine_downtime_ended": "Простой станка закончен",
  "production.machine_downtime_started": "Простой станка начат",
  "production.machine_length_corrected": "Длина на станке исправлена",
  "production.machine_offset_set": "Поправка станка задана",
  "production.machine_run_closed": "Прогон станка закрыт",
  "production.machine_run_count_fixed": "Количество прогона станка исправлено",
  "production.machine_run_verified": "Прогон станка проверен",
  "production.machine_write_done": "Запись на станок выполнена",
  "production.machine_write_failed": "Запись на станок не удалась",
  "production.machine_write_queued": "Запись на станок поставлена в очередь",
  "production.manual_job_cancelled": "Ручная работа отменена",
  "production.manual_job_material_issued": "Материал на ручную работу выдан",
  "production.manual_job_material_not_issued": "Материал на ручную работу не выдан",
  "production.manual_job_progress": "Ход ручной работы внесён",
  "production.manual_job_started": "Ручная работа начата",
  "production.marking_cancelled": "Маркировка отменена",
  "production.marking_halt_released": "Остановка маркировки снята",
  "production.marking_manual_queued": "Маркировка поставлена вручную",
  "production.marking_printed_outside": "Маркировка напечатана вне ERP",
  "production.marking_printer_clear_requested": "Запрошено отвязать принтер маркировки",
  "production.marking_queued": "Маркировка поставлена в очередь",
  "production.marking_reconciled": "Маркировка сверена",
  "production.marking_reprinted": "Маркировка напечатана повторно",
  "production.marking_size_deviation": "Размер маркировки отличается от нормы",
  "production.qc_box_accepted": "Коробка принята ОТК",
  "production.reopened": "Задание открыто заново",
  "production.rework_cancelled": "Доработка отменена",
  "production.rework_handed_in": "Доработка сдана",
  "production.setup_configured": "Наладка станка настроена",
  "production.vna_bench_closed_unrestored": "Стенд КСВН закрыт без восстановления",
  "production.vna_bench_closed_without_vna": "Стенд КСВН закрыт без анализатора",
  "production.vna_bench_matings_not_counted": "Сочленения на стенде КСВН не посчитаны — внесите вручную",
  "production.vna_bench_restore_waived": "Восстановление стенда КСВН не требуется",
  "production.vna_bench_session_stopped_by_admin": "Сеанс стенда КСВН остановлен администратором",
  "production.vna_screen_activated": "Экран КСВН включён",
  "production.vna_screen_created": "Экран КСВН создан",
  "production.vna_screen_deactivated": "Экран КСВН выключен",
  "production.vna_screen_default_moved": "Экран КСВН по умолчанию изменён",
  "production.vna_screen_saved": "Экран КСВН сохранён",
  "production.vswr_passed": "КСВН пройден",
  "purchasing.internal_project_created": "Внутренний проект закупки создан",
  "purchasing.internal_project_updated": "Внутренний проект закупки исправлен",
  "purchasing.internal_project_closed": "Внутренний проект закупки закрыт",
  "purchasing.internal_project_reopened": "Внутренний проект закупки открыт заново",
  "purchasing.invoice_upload_created": "Счёт загружен",
  "purchasing.invoice_upload_updated": "Загруженный счёт обновлён",
  "purchasing.invoice_upload_unchanged": "Загруженный счёт без изменений",
  "purchasing.item_created": "Позиция каталога закупки создана",
  "purchasing.item_updated": "Позиция каталога закупки исправлена",
  "purchasing.item_archived": "Позиция каталога закупки убрана в архив",
  "purchasing.item_merged": "Позиции каталога закупки объединены",
  "purchasing.item_alias_added": "Синоним позиции добавлен",
  "purchasing.item_alias_removed": "Синоним позиции убран",
  "purchasing.item_line_linked": "Позиция каталога привязана к строке закупки",
  "purchasing.item_lot_linked": "Позиция каталога привязана к партии",
  "purchasing.item_lot_unlinked": "Позиция каталога отвязана от партии",
  "purchasing.supplier_updated": "Поставщик исправлен",
  "purchasing.supplier_archived": "Поставщик убран в архив",
  "purchasing.supplier_unarchived": "Поставщик возвращён из архива",
  "purchasing.supplier_name_mapped": "Название поставщика сопоставлено",
  "purchasing.upd_manual_saved": "УПД внесён вручную",
  "purchasing.upd_manual_dropped": "Ручной УПД убран",
  "purchasing.upd_parse_queued": "Разбор УПД поставлен в очередь",
  "purchasing.upd_pdf_uploaded": "PDF УПД загружен",
  "purchasing.upd_pdf_parsed": "PDF УПД разобран",
  "purchasing.upd_project_set": "Проект УПД назначен",
  "purchasing.upd_scan_imported": "Скан УПД загружен",
  "purchasing.upd_verified": "УПД проверен",
  "purchasing.upd_unverified": "Проверка УПД снята",
  "references.crimp_link_changed": "Связь обжима изменена",
  "references.crimp_target_changed": "Цель обжима изменена",
  "references.equipment_instrument_bound": "Оборудование привязано к средству измерения",
  "references.equipment_name_changed": "Название оборудования изменено",
  "shipping.goods_shipped_out": "Готовая продукция отгружена",
  "techcards.kb_excluded": "КБ исключена из заказа",
  "techcards.kb_restored": "КБ возвращена в заказ",
  "warehouse.label_template_reset": "Шаблон этикетки сброшен",
  "warehouse.label_template_saved": "Шаблон этикетки сохранён",
  "warehouse.lot_label_requested": "Этикетка партии запрошена",
  "warehouse.misreceipt": "Ошибочный приход отмечен",
  "warehouse.receipt_closed": "Приход закрыт",
  // Пишет скрипт сопровождения вне backend/app (EXTERNAL_EVENT_TYPES в backend/tests/test_audit_event_names.py).
  "references.tech_record_value_corrected": "Значение справочника исправлено по документу производителя",
  // Имена событий, которые запишут следующие правки (названия заданы заранее, чтобы не трогать словарь снова).
  "techcards.project_card_deleted": "Карточка ТК удалена",
  "requests.request_updated": "Заявка исправлена",
  "requests.request_withdrawn": "Заявка отозвана",
};

const DETAIL_LABELS: Record<string, string> = {
  expected_arrival: "ожид. дата",
  previous_expected_arrival: "была ожид. дата",
  actual_arrival: "факт. дата",
  number: "№", factory_number: "заводской №", assembly: "сборка", project: "проект", item_index: "КБ", quantity: "кол-во", grn: "ГРН", from: "откуда", to: "куда",
  storage_location: "место", code: "код", reason: "причина", revision: "ревизия", operations: "операций", warnings: "предупреждений",
  from_status: "было", to_status: "стало", legacy_id: "ID", outbox_message_id: "фоновое задание", package: "пакет", kind: "вид", inherited: "из проекта",
  good: "годных", defect: "брак", accepted: "принято", rejected: "отклонено", disposition: "решение",
  act_reference: "акт", box: "коробка", scrapped: "списано, шт", before_disposition: "решение было",
  before_act_reference: "акт был", before_decided_by: "решил", before_decided_at: "решено было", pieces: "штук",
  concession_box: "коробка допуска", concession: "допуск по браку", numbers: "номера", handed: "сдано, шт",
  launched: "запущено, шт", run: "тираж, шт", over_run: "больше тиража на, шт", replacements: "замена списанному",
  rest: "осталось на доработке, шт", handed_in_at: "сдано", after_rework: "после доработки", reserved: "резерв", shortfall: "недобор", lines: "строк", handout_location: "место выдачи",
  finished_good: "ГП", ordered: "заказано", verdict: "вердикт", inventory_number: "инв. №", operator: "монтажник",
  skills: "компетенций", allowed: "допущено", holidays: "праздников", absences: "отсутствий", shift_start: "смена с",
  shift_finish: "до", effective_seconds: "секунд в смене", transfer_batch: "передаточная партия", max_crew: "людей",
  first_ready: "первая готовность", finish: "окончание", idle_seconds: "простой, с", fields: "поля", pl: "PL", dn: "DN",
  moves: "перемещений", materials: "материалов", inputs: "входов", projects: "проектов", replan: "перепланировать",
  events: "записей", task_number: "задание", performer: "исполнитель", pressed_by: "нажал",
  level: "уровень", access_level: "уровень доступа", shop_worker: "монтажник", site_master: "мастер площадки",
  login: "логин", role: "прежняя роль", changes: "изменения", exceptions: "исключения", levels: "уровни", people: "люди",
  note: "примечание", notes: "не сохранено", viewed: "сотрудник",
  act_quantity: "кол-во по акту", location: "место",
  source: "источник", target: "куда", users: "сотрудников", head: "руководитель", previous: "был",
  scopes: "области", expires_at: "до", tls: "сертификат", topic: "задание", attempts: "попыток", error: "ошибка", released: "снято",
  method: "способ", password: "пароль", pin: "PIN", email: "почта", name: "наименование", department: "отдел", site: "площадка",
  key: "ключ", supplier: "поставщик", suppliers: "поставщиков", auto: "автоматически", received_by: "принял",
  kd_article: "артикул КД", position_name: "позиция", lot_grn: "ГРН партии", lot_package: "пакет партии",
  lot_article: "артикул партии", lot_name: "партия", match_kind: "как найдено", via: "через", order_number: "заказ",
  currency: "валюта", price: "цена", price_with_vat: "цена с НДС", sum: "сумма", first: "с", last: "по", count: "штук",
  archived_rows: "строки в архиве",
  file_name: "файл", size: "размер", version: "версия", printer: "принтер", copy_from: "копия с", width_mm: "ширина, мм",
  height_mm: "высота, мм", calibrated: "калибровка", field: "поле", value: "значение", status: "статус",
  defect_number: "брак №", planned_start: "начало по плану", planned_finish: "конец по плану", resized: "изменено",
  dropped: "снято", line: "строка", declined: "отказались", grn_category: "категория ГРН", quality_state: "качество",
  quality_basis: "основание", quality_version: "версия качества", fact_quantity: "кол-во по факту",
  accepted_quantity: "принято, шт", created: "создано", updated: "обновлено", removed: "убрано", restored: "возвращено", cards: "карточек",
  dry_run: "пробный прогон", cells: "ячеек", kept: "оставлено", missing: "не найдено", filled: "заполнено",
  aliases: "синонимов", aliases_added: "синонимов добавлено", aliases_removed: "синонимов убрано", refused: "отказано",
  cables_changed: "кабелей изменено", full_names_changed: "полных имён изменено", rows: "строк", left: "осталось",
  schema_version: "версия схемы", records: "записей", skipped_edited_in_erp: "пропущено (исправлено в ERP)",
  skipped_deleted_in_erp: "пропущено (удалено в ERP)", terminals_unrefreshed: "терминалы остались прежними, строка листа пропущена",
  terminals_not_added: "терминалы не добавлены", tab: "вкладка", before: "было", after: "стало", shipment: "отправка",
  assemblies: "сборок", templates: "шаблонов", ops: "операций", mode: "режим", auto_route: "маршрут автомата",
  final_route: "итоговый маршрут", pack_raised: "упаковка поднята", legacy_unit_id: "ID", category: "категория",
  warehouse_grn: "ГРН склада", purpose: "назначение", designation: "обозначение", assigned: "присвоено",
  errors: "ошибок", lots: "партий", warehouse: "склад", site_name: "наименование (сайт)", status_before: "было",
  instrument_ids: "средств измерения", before_carrier: "перевозчик было", after_carrier: "перевозчик стало",
  before_contact: "контакт было", after_contact: "контакт стало", before_phone: "телефон было", after_phone: "телефон стало",
  before_receiver: "получатель было", after_receiver: "получатель стало", before_shipping_point: "адрес отгрузки было",
  after_shipping_point: "адрес отгрузки стало", before_terms: "условия было", after_terms: "условия стало",
  before_upd_type: "тип УПД было", after_upd_type: "тип УПД стало", schema: "схема", total: "всего",
  card_now: "в карточке или справочнике теперь",
  job_title: "должность", qualification: "квалификация", personnel_number: "таб. №", manager: "руководитель", active: "активен",
};

/* Детали событий «Заказчик …» (`shipping.customer_*`): те же ключи в других событиях значат другое, поэтому отдельно.
   `before_x` / `after_x` — «x было» / «x стало». */
const CUSTOMER_EVENT = "shipping.customer_";
const CUSTOMER_LABELS: Record<string, string> = {
  customer: "заказчик", name: "название", inn: "ИНН", kpp: "КПП", comment: "комментарий", default_terms: "условия доставки по умолчанию",
  default_carrier: "ТК по умолчанию", verified_by: "проверил", text: "адрес", consignee: "грузополучатель", person: "получатель",
  phone: "телефон", kind: "вид", value: "значение", record: "запись справочника", decision: "было решено", main: "основной",
  was_main: "был основным", record_restored: "запись возвращена из архива", record_archived: "запись убрана в архив",
  carrier_cleared: "ТК по умолчанию снята", source: "как на проекте", projects: "привязано проектов", project: "проект", moved_from: "от кого", moved_to: "к кому", main_moved: "основным стал",
  linked: "поставлено в карточках и отправках", released: "снято в карточках и отправках", followed: "изменено карточек и отправок",
  skipped_pickup: "не изменено (самовывоз)", kept_papers: "не изменено (на бумаге)",
};
const CUSTOMER_WORDS: Record<string, string> = {
  address: "адрес", contact: "получатель", carrier: "ТК", added: "добавлено в справочник", same: "отнесено к записи", hidden: "убрано",
};
/** Значение без подписи показывается, только если это слова: не ключ записи, не хеш, не «true» и не время машины. */
const humanText = (value: unknown) => typeof value === "number" || (typeof value === "string" && !UUID.test(value) && !HASHLIKE.test(value)
  && !/^(?:true|false|null)$/i.test(value) && !/^\d{4}-\d\d-\d\dT/.test(value));
function customerDetails(details: Record<string, unknown>): string[] {
  return Object.entries(details).flatMap(([key, value]) => {
    const [, when, base] = /^(?:(before|after)_)?(.+)$/.exec(key) ?? ["", undefined, key];
    // Когда проверил — время самого события; ссылки — не для чтения.
    if (base === "verified_at" || base.endsWith("_id")) return [];
    const text = key === "kind" || key === "decision" ? CUSTOMER_WORDS[String(value)] ?? String(value) : String(value ?? "");
    if (!(base in CUSTOMER_LABELS) && (!text || !humanText(value))) return [];
    const label = CUSTOMER_LABELS[base] ?? "прочее";
    if (!when) return text ? [`${label}: ${text}`] : [];
    return [`${label} ${when === "before" ? "было" : "стало"}: ${text || "—"}`];
  });
}

/* Служебное: ключи клиента и отпечатки входа — для расследований, не для чтения. */
const NOISE_KEYS = new Set(["client_key", "identifier_hash", "undo_data", "attempts_before"]);   // последнее сказано словами в `message`
/* Пароль, PIN, токен, секрет, хеш, cookie: значение не показывается никогда (по имени ключа, в любом месте имени) —
   только «изменён» / «задан»; ключ без подписи с таким именем не показывается вовсе. */
const SECRET_KEY = /(^|_)(pin|password|passwd|token|secret|hash|cookie|cookies|authorization|credential|credentials|apikey)(_|$)/;
function secretWord(key: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  return /(^|_)pin(_|$)/.test(key) ? "задан" : "изменён";
}
/* Значения «способа» и пароля словами экрана. */
const WORDS: Record<string, string> = { pin: "PIN", password: "пароль", "сменён": "изменён", "назначен": "назначен" };
const MODE_WORDS: Record<string, string> = { "": "закрыт", none: "закрыт", view: "просмотр", edit: "полный" };
/* Исключения доступа сотрудника: пусто = «как у уровня», «none» = закрыт (access.py: пустая запись — нет исключения). */
const PERSON_MODE_WORDS: Record<string, string> = { ...MODE_WORDS, "": "как у уровня" };

/* Английские значения полей по-русски (точное совпадение): состояния качества, способы привязки, источники. */
const VALUE_WORDS: Record<string, string> = {
  RELEASED: "допущено", QTN: "карантин", IQH: "входной контроль", REJECTED: "отклонено", NOT_REQUIRED: "не требуется",
  created: "создан", updated: "обновлён", unchanged: "без изменений", archived: "в архиве", closed: "закрыт", cancelled: "отменён",
  manual: "вручную", exact: "точно", ambiguous: "неоднозначно", auto: "автоматически", scan_undo: "отмена скана",
  project: "проект", name: "наименование", other_colour: "другой цвет", output: "выработка", rotation: "ротация", regrouped: "перегруппировано",
  project_deleted: "проект удалён", new: "новый", arrival: "приход", delivery: "поставка", stock: "склад",
  pending: "ждёт", done: "выполнено", failed: "ошибка", queued: "в очереди", ok: "в порядке",
  true: "да", false: "нет",
};
/** «fuzzy-name» → «по сходству: наименование». */
function valueWord(value: string): string | undefined {
  if (VALUE_WORDS[value]) return VALUE_WORDS[value];
  const fuzzy = /^fuzzy-(.+)$/.exec(value);
  return fuzzy ? `по сходству: ${VALUE_WORDS[fuzzy[1]] ?? fuzzy[1]}` : undefined;
}
/* Хеш, отпечаток и ссылка-хвост «856872c13cf5…» — не для чтения. */
const HASHLIKE = /^(?=[0-9a-f…]*[a-f])(?=[0-9a-f…]*\d)[0-9a-f]{8,}…?$/i;

/* Разделы доступов в записях «Доступы уровней/сотрудника» (ключи секций, как в матрице). */
const SECTION_NAMES: Record<string, string> = {
  projects: "Проекты", techcards: "Техкарты проектов", etksizes: "ЭТК: правка размеров", erptctpl: "Шаблоны техкарт",
  tcgen: "Генератор техкарт", erpref: "Справочник", erprefadd: "Справочник: добавление", production: "Планирование и производственный план",
  eqsetup: "Наладка оборудования", myops: "Задания (мои операции)", quality: "ОТК", newrequest: "Оформить заявку",
  myrequests: "Мои заявки", requests: "Заявки", procurement: "Снабжение", receiving: "Приёмка", warehouse: "Склад",
  fulfillment: "Комплектация — набор (резерв)", handout: "Выдача и возвраты со списанием", shipping: "Отгрузка — данные отправок (менеджер)",
  shipping_goods: "Отгрузка — складские действия", ship_no_upd: "Отгрузка без УПД", scan: "Сканирование документов", print: "Печать документов",
  operations: "Системный журнал", hr: "Кадры", machine_control: "Управление станками", staffdir: "Сотрудники", access: "Доступы",
};

/* Уровни доступа по ключу: `level` и `access_level` в деталях событий хранят ключ, а не подпись. */
const LEVEL_NAMES: Record<string, string> = {
  superadmin: "Суперадминистратор", admin: "Администратор", commercial: "Коммерческое руководство",
  tech_lead: "Технический руководитель", pm: "Менеджер по проектам", storekeeper: "Кладовщик", foreman: "Бригадир",
  operator: "Оператор",
};
const LEVEL_KEYS = new Set(["level", "access_level"]);

/* Имена полей, которые события пишут списком («fields», «inherited»). */
const FIELD_LABELS: Record<string, string> = {
  carrier: "перевозчик", contact: "контакт", phone: "телефон", receiver: "получатель", shipping_point: "адрес отгрузки",
  terms: "условия", upd_type: "тип УПД", deadline: "срок", note: "примечание", address: "адрес", customer: "заказчик",
  supplier: "поставщик", site_name: "наименование (сайт)", manufacturer: "изготовитель", country: "страна",
  address_id: "адрес из справочника", contact_id: "получатель из справочника",
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/* Служебное: id, ключ повтора, отпечаток и сохранённый ответ повтора — не для людей. */
const HIDDEN_KEY = /(^id$|_id$|_ids$|commit$|^replay_key$|^idempotency_key$|^fingerprint$|^result$)/;

/** Подтверждение приёмки сверх сданного (20.11): «Сдано по заданиям 1 · принято 15 · сверх 14 · подтвердил Алексей». */
function beyondTasks(value: unknown): string {
  if (!value || typeof value !== "object") return shown(value);
  const item = value as Record<string, unknown>;
  const handed = item.has_tasks === false ? "Заданий в ERP нет" : `Сдано по заданиям ${shown(item.handed_over) || "0"}`;
  return [handed, `принято ${shown(item.accepted)}`, `сверх ${shown(item.beyond)}`, item.confirmed_by ? `подтвердил ${shown(item.confirmed_by)}` : ""]
    .filter(Boolean).join(" · ");
}

/** Раздел события: самый длинный подходящий префикс («production.qc_accepted» — ОТК, а не Производство). */
export function auditModule(eventType: string): string {
  let best: { label: string; length: number } | undefined;
  for (const { label, prefixes, chipOnly } of AUDIT_MODULES) {
    if (chipOnly) continue;
    for (const prefix of prefixes) {
      const hit = eventType.startsWith(prefix) || eventType.startsWith(`${prefix.replace(/\.$/, "")}.`);
      if (hit && (!best || prefix.length > best.length)) best = { label, length: prefix.length };
    }
  }
  return best?.label ?? "";
}

/** Коды событий, у которых русское название содержит слова поиска: сервер не знает подписей экрана, поэтому экран
    сам переводит слова в коды (`q_event`): от 3 знаков и не больше 50 кодов (иначе запрос не помещается). */
export const NAME_SEARCH_MIN = 3;
export const NAME_SEARCH_MAX = 50;
export function eventNameSearch(query: string): { types: string[]; truncated: boolean; tooShort: boolean } {
  const needle = query.trim().toLowerCase();
  if (!needle) return { types: [], truncated: false, tooShort: false };
  if (needle.length < NAME_SEARCH_MIN) return { types: [], truncated: false, tooShort: true };
  const all = Object.entries(EVENT_NAMES).filter(([, name]) => name.toLowerCase().includes(needle)).map(([type]) => type);
  return { types: all.slice(0, NAME_SEARCH_MAX), truncated: all.length > NAME_SEARCH_MAX, tooShort: false };
}

/** Сотрудник журнала по-русски: служебные «сотрудники» системы пишутся латиницей в самой записи. */
const SYSTEM_ACTORS: Record<string, string> = {
  "ERP Integration": "Интеграция ERP", "ERP migration": "Перенос данных ERP", "Identity": "Система входа",
  "System": "Система", "ERP": "ERP",
};
export function auditActorName(name: string): string { return SYSTEM_ACTORS[name] ?? name; }
export function auditDepartmentName(name: string): string { return name === "System" ? "Система" : name; }

/** «warehouse.written_off» → «Списание со склада»; неизвестный тип — «Склад: прочее событие» (контрактный тест
    backend/tests/test_audit_event_names.py не даёт такому типу попасть в код без названия). Назначение руководителя
    без руководителя в записи — «снят». */
export function auditEventName(eventType: string, details?: Record<string, unknown>): string {
  if (eventType === "identity.department_head_set" && details && !details.head) return "Руководитель отдела снят";
  return EVENT_NAMES[eventType] ?? `${auditModule(eventType) || "Событие"}: прочее событие`;
}

function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  if (typeof value === "boolean") return value ? "да" : "нет";
  if (typeof value === "string") return UUID.test(value) || HASHLIKE.test(value) ? "" : FIELD_LABELS[value] ?? valueWord(value) ?? trimNumber(value);
  if (typeof value === "number") return trimNumber(String(value));
  if (Array.isArray(value)) {
    if (value.every((item) => typeof item !== "object" || item === null)) return value.map(shown).filter(Boolean).join(", ");
    return String(value.length);
  }
  if (typeof value === "object") return String(Object.keys(value as object).length);
  return String(value);
}

/** «39.000000» → «39», «0.900» → «0,9». */
function trimNumber(value: string): string {
  return /^-?\d+\.\d+$/.test(value) ? value.replace(/\.?0+$/, "").replace(".", ",") : value;
}

/** Ответ кладовщика в окне приёмки о сомнительном количестве УПД: «прочитано 250, подтверждено», «прочитано 250, принято 205»;
 *  принято не то, что он ввёл по документу (факт меньше), — названы оба числа. */
function quantityAnswer(value: unknown): string {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "";
  const { read, answer, accepted } = value as Record<string, unknown>;
  const [was, said, took] = [read, answer, accepted].map((item) => typeof item === "string" ? item.trim() : "");
  if (!was || !said) return "";
  const shownRead = /^\d/.test(was) ? `прочитано ${trimNumber(was)}` : was;
  const expected = said === "подтверждено" ? was : said.replace(/^введено /, "");
  const taken = took && took !== expected ? `, принято ${trimNumber(took)}` : "";
  return said === "подтверждено" ? `${shownRead}, подтверждено${taken}` : taken ? `${shownRead}, ${said}${taken}` : `${shownRead}, принято ${trimNumber(expected)}`;
}

/** О цвете спросили (`wire: false` — не провод), и кладовщик подтвердил имя (`receipts_application`, 28.12.2026): вопрос, имя, строка УПД. */
function wireColour(value: unknown): string {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "";
  const { question, name, document, wire } = value as Record<string, unknown>;
  const said = [question, name, document].map((item) => typeof item === "string" ? item.trim() : "");
  const about = wire === false ? "цвет" : /проверьте (размер|марку)/.test(said[0]) ? "провод" : "цвет провода";
  return said[1] ? `${about}: спросили «${said[0]}», подтверждено «${said[1]}»${said[2] ? `, в УПД «${said[2]}»` : ""}` : "";
}

/** «changes» — JSON-строка (или объект) вида {поле: [было, стало]}: «площадка: ЦАР → ЖУК»; пустое — ничего. */
function changeText(value: unknown, modeWords: Record<string, string> = MODE_WORDS): string {
  let data = value;
  if (typeof data === "string" && data.trim().startsWith("{")) {
    try { data = JSON.parse(data); } catch { return ""; }
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) return shown(data);
  const word = (field: string, item: unknown) => {
    const text = typeof item === "string" ? item : item === null || item === undefined ? "" : String(item);
    if (field in SECTION_NAMES) return modeWords[text] ?? text;
    if (field === "access_level" || field === "level") return LEVEL_NAMES[text] ?? text;
    return shown(item) || "—";
  };
  return Object.entries(data as Record<string, unknown>).map(([field, change]) => {
    const label = SECTION_NAMES[field] ?? DETAIL_LABELS[field];
    if (!label) return "";
    return Array.isArray(change) && change.length === 2
      ? `${label}: ${word(field, change[0])} → ${word(field, change[1])}`
      : `${label}: ${word(field, change)}`;
  }).filter(Boolean).join("; ");
}

const person = (value: unknown) => shown(value);

/** «Исправить позицию» (0272) фразой: «КБ7 → КБ5, 58 · короба: 5 — 15, 6 — 15 · новый ГРН: … · причина: …»; у отмены —
 *  какой ГРН вернулся. */
const ITEM_CORRECTION_EVENTS = new Set(["shipping.item_corrected", "shipping.item_correction_undone",
  "shipping.shipment_item_corrected", "shipping.shipment_item_correction_undone"]);
function itemCorrection(details: Record<string, unknown>, undone: boolean): string[] {
  const pairs = (value: unknown) => Array.isArray(value) ? value.filter(Array.isArray).map(([what, quantity]) => `${shown(what)} — ${shown(quantity)}`).join(", ") : "";
  const boxes = pairs(details.boxes), shipments = pairs(details.shipments), removed = shown(details.removed_line);
  return [details.project && `проект: ${shown(details.project)}`, `${shown(details.from)} → ${shown(details.to)}, ${shown(details.quantity)}`,
    shipments && `отправки: ${shipments}`, boxes && `короба: ${boxes}`, removed && `ушла строка: ${removed}`,
    details.to_grn && (undone ? `ГРН снова: ${shown(details.from_grn)} (акт ${shown(details.to_grn)} снят)`
      : `новый ГРН: ${shown(details.to_grn)} (был ${shown(details.from_grn)})`), details.reason && `причина: ${shown(details.reason)}`]
    .filter(Boolean) as string[];
}

/** События, у которых детали читаются фразой, а не набором «ключ: значение». Пусто — общий разбор. */
function eventDetails(eventType: string, details: Record<string, unknown>): string[] | undefined {
  if (eventType === "identity.department_renamed") {
    const users = details.users === undefined ? "" : `сотрудников: ${shown(details.users)}`;
    return [`было: ${shown(details.source)} → стало: ${shown(details.target)}`, users].filter(Boolean);
  }
  if (eventType === "identity.department_head_set") {
    const head = person(details.head);
    const previous = person(details.previous);
    const department = shown(details.department);
    return [department && `отдел: ${department}`, head ? `руководитель: ${head}` : previous ? `снят: ${previous}` : "",
      head && previous ? `был: ${previous}` : ""].filter(Boolean) as string[];
  }
  if (eventType === "identity.api_token_created") {
    const scopes = String(details.scopes ?? "").split(",").map((item) => item.trim()).filter(Boolean)
      .map((item) => TOKEN_SCOPES[item] ?? item).join(", ");
    const until = typeof details.expires_at === "string" && details.expires_at ? formatDay(viewerDay(details.expires_at)) : "";
    return [`токен: ${shown(details.name)}`, scopes && `области: ${scopes}`, until && `до ${until}`].filter(Boolean) as string[];
  }
  if (eventType === "references.tech_record_value_corrected") {
    const source = shown(details.source ?? details.reason);
    return [`артикул: ${shown(details.article)}`, `поле: ${shown(details.field)}`,
      `было: ${shown(details.old) || "—"} → стало: ${shown(details.new) || "—"}`, source && `источник: ${source}`].filter(Boolean) as string[];
  }
  if (eventType === "references.record_archived" || eventType === "references.record_restored") {
    const tab = String(details.tab ?? "");
    const brought = Array.isArray(details.brought_up_to_date) ? details.brought_up_to_date.map(String) : [];
    return [`таблица: ${REFERENCE_TAB_TITLES[tab] ?? "база данных"}`, `запись: ${shown(details.display_text)}`,
      `причина: ${shown(details.reason) || "—"}`, brought.length ? `обновлено из действующей строки: ${[...new Set(brought.map(fieldTitle))].join(", ")}` : ""]
      .filter(Boolean);
  }
  if (eventType === "production.vna_check_repeat_asked" || eventType === "production.vna_check_abandoned") {
    const out = Array.isArray(details.out) ? details.out.map(shown).filter(Boolean).join("; ") : "";
    const last = typeof details.last_at === "string" ? `, последнее ${formatDateTime(details.last_at)}` : "";
    // Съёмку эталонной кривой сравнивают не с допуском, а подключения между собой: `seen` — что она успела показать.
    const seen = Array.isArray(details.seen) ? details.seen.map(shown).filter(Boolean).join("; ") : "";
    const what = details.kind === "reference" ? "съёмка эталонной кривой" : details.kind === "weekly" ? "еженедельная" : "ежемесячная";
    return eventType === "production.vna_check_abandoned" ? [what, `снято подключений: ${shown(details.made)}${last}`,
      details.kind ? seen : out ? `вне допуска: ${out}` : Number(details.made) > 0 ? "всё снятое в допуске" : "", details.operator ? `проводил: ${shown(details.operator)}` : "",
      details.because === "calibration" ? "калибровка закончилась: проверка пойдёт с первого подключения"
        : details.new_session_id && details.new_session_id !== details.session_id ? "новая начата в другом сеансе" : "начата новая"].filter(Boolean)
      : [`мера: ${shown(details.piece)}`, out && `вне допуска: ${out}`, `причина: ${shown(details.reason)}`].filter(Boolean);
  }
  if (eventType === "techcards.partner_change_accepted" || eventType === "techcards.partner_change_kept") {
    const rows = Array.isArray(details.rows) ? details.rows.map(shown).filter(Boolean).join("; ") : "";
    return [`проект: ${shown(details.project)}`, `КБ: ${shown(details.item_index)}`, `название: ${shown(details.name)}`,
      rows && `${eventType === "techcards.partner_change_accepted" ? "состав" : "партнёр предлагал"}: ${rows}`,
      details.why ? `почему спрашивали: ${shown(details.why)}` : ""].filter(Boolean);
  }
  if (eventType === "techcards.kitset_kb_from_snapshot") {
    return [`проект: ${shown(details.project)}`, `КБ: ${shown(details.kbs)}`, `снимок: ${shown(details.snapshot)}`,
      `версия карточки: ${shown(details.version)}`, `причина: ${shown(details.reason)}`, shown(details.summary)].filter(Boolean);
  }
  if (eventType === "techcards.partner_change_skipped") {
    return [`проект: ${shown(details.project)}`, `КБ и число изменений: ${shown(details.kbs)}`, details.why ? `почему: ${shown(details.why)}` : "",
      details.summary ? `партнёр хотел: ${shown(details.summary)}` : ""].filter(Boolean);
  }
  if (eventType === "production.vna_check_piece_removed") return [`снято: ${shown(details.piece)}`];
  if (eventType === "warehouse.agent_bench_key_recovered") {
    const state = String(details.key_state ?? "");
    const why = state === "ending" ? `кончался (осталось дней: ${shown(details.days_left)})` : BENCH_KEY_STATES[state] ?? shown(state);
    return [`ПК: ${shown(details.pc)}`, "выдан ключ прежнего вида, без права стенда", `прежний ключ: ${why}`];
  }
  if (eventType === "fulfillment.positions_renamed") {
    const positions = Array.isArray(details.positions) ? details.positions.map(String).join("; ") : "";
    return [shown(details.number), positions, details.reason && `причина: ${shown(details.reason)}`].filter(Boolean) as string[];
  }
  if (eventType === "identity.api_token_revoked") return [`токен: ${shown(details.name)}`];
  if (eventType.startsWith(CUSTOMER_EVENT)) return customerDetails(details);
  if (ITEM_CORRECTION_EVENTS.has(eventType)) return itemCorrection(details, eventType.endsWith("_undone"));
  if (eventType === "production.qc_auto_accept_skipped") return ["годный замер есть — примите изделие вручную, когда ЭТК задания прочитается"];
  return undefined;
}

/** Названия баз «Базы данных», как их показывают вкладки (stored «prov» — вкладка «Монтажные провода»). */
const REFERENCE_TAB_TITLES: Record<string, string> = (() => {
  const titles: Record<string, string> = Object.fromEntries(REFERENCE_TAB_GROUPS.flatMap((group) => group.tabs.map((tab) => [tab.id, tab.label])));
  return { ...titles, prov: titles.cab_wire ?? "Монтажные провода", mat: titles.mat ?? "Расходники" };
})();

/** Чем был плох ключ ПК стенда ВАЦ, когда ему выдали новый (`scan_agent_install.py`, `_key_trouble`). */
const BENCH_KEY_STATES: Record<string, string> = {
  expired: "истёк", revoked: "отозван", issuer_closed: "выпустивший сотрудник отключён", none: "не было", not_arrived: "выдан, но до ПК не дошёл",
};

/** Области ключа API, как их называет экран «Ключи API». */
const TOKEN_SCOPES: Record<string, string> = {
  tcgen: "Генератор техкарт", assembly: "Черновики сборки", "refs:read": "Чтение базы данных", "refs:write": "Загрузка в базу данных",
  "labels:print": "Печать этикеток (агент склада)", "scan:upload": "Сканирование УПД (агент склада)", "machine:report": "Снимки станка (мост на ПК станка)",
};

/** Детали события одной строкой: русские подписи, без UUID, служебных id, ключей клиента и хешей. Ключ без подписи
    показывается значением под общей подписью «прочее» (не пропадает), кроме секретов: значение пароля, PIN, токена,
    cookie и хеша не показывается никогда. Строки с UUID-ключом (количество по каждой строке) сводятся в «строк: N». */
export function auditDetails(details: Record<string, unknown>, eventType = ""): string {
  const phrase = eventDetails(eventType, details);
  if (phrase) return phrase.join(" · ");
  const entries = Object.entries(details);
  const keyed = entries.filter(([key]) => UUID.test(key)).length;
  // Квитанция повтора (есть отпечаток): её `key` — ключ повтора, как `replay_key` (старые «Готово» очереди резки).
  const replay = "fingerprint" in details;
  const labelOf = (key: string) => key === "name" && eventType.startsWith("identity.user_") ? "ФИО" : DETAIL_LABELS[key];
  const rest: string[] = [];
  const parts: string[] = [];
  for (const [key, value] of entries) {
    if (HIDDEN_KEY.test(key) || NOISE_KEYS.has(key) || UUID.test(key) || (replay && key === "key")) continue;
    if (key === "reading") { const text = quantityAnswer(value); if (text) { parts.push(text); continue; } }
    if (key === "wire_colour") { const text = wireColour(value); if (text) parts.push(text); continue; }
    if (key === "beyond_tasks") { const text = beyondTasks(value); if (text) parts.push(text); continue; }
    const label = labelOf(key);
    const text = key === "changes" ? changeText(value, eventType === "identity.user_access_saved" ? PERSON_MODE_WORDS : MODE_WORDS)
      : LEVEL_KEYS.has(key) && typeof value === "string" ? LEVEL_NAMES[value] ?? shown(value)
      : key === "topic" && typeof value === "string" ? auditEventName(value)
      : SECRET_KEY.test(key) ? secretWord(key, value)
      : key === "method" && typeof value === "string" ? WORDS[value] ?? shown(value)
      : shown(value);
    if (!text) continue;
    if (label !== undefined) parts.push(`${label}: ${text}`);
    else if (!SECRET_KEY.test(key)) rest.push(text);
  }
  if (Array.isArray(details.lines)) for (const line of details.lines as unknown[]) {
    const item = line && typeof line === "object" ? line as Record<string, unknown> : {};
    const text = [quantityAnswer(item.reading), wireColour(item.wire_colour)].filter(Boolean).join(", ");
    if (text) parts.push([shown(item.legacy_id), text].filter(Boolean).join(": "));
  }
  if (rest.length) parts.push(`прочее: ${rest.join(", ")}`);
  if (keyed) parts.push(`строк: ${keyed}`);
  return parts.join(" · ");
}

/** «Было → стало» по строкам состава: КБ и её строки (`techcards.kitset_kb_from_snapshot`). Другой вид — нет строк. */
export function auditRows(details: Record<string, unknown>): Array<{ kb: string; lines: string[] }> {
  const rows = details.rows;
  if (!rows || typeof rows !== "object" || Array.isArray(rows)) return [];
  return Object.entries(rows as Record<string, unknown>)
    .map(([kb, lines]) => ({ kb, lines: Array.isArray(lines) ? lines.filter((line): line is string => typeof line === "string") : [] }))
    .filter((item) => item.lines.length > 0);
}

/** Ошибка фонового задания одной русской строкой; сырой текст остаётся под «Подробнее». */
export function errorSummary(raw: string | null | undefined): string {
  const text = String(raw ?? "").trim();
  if (!text) return "";
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  let line = text.includes("Traceback") && !/^[A-Za-z_][\w.]*(Error|Exception)\b/.test(text)
    ? lines[lines.length - 1] : text.split(/\s*Traceback/)[0].split(/\r?\n/)[0].trim();
  // «partner projects: FeedError: лента партнёра: ответ 502» → «лента партнёра: ответ 502».
  while (/^[A-Za-z_][\w. ]*: /.test(line) && /[А-Яа-яЁё]/.test(line.replace(/^[A-Za-z_][\w. ]*: /, ""))) {
    line = line.replace(/^[A-Za-z_][\w. ]*: /, "");
  }
  if (/[А-Яа-яЁё]/.test(line)) {
    const cut = line.length > 160 ? `${line.slice(0, 157)}…` : line;
    return cut.charAt(0).toUpperCase() + cut.slice(1);
  }
  const key = /^KeyError: ['"]?([^'"]+)['"]?/.exec(line);
  if (key) return `В задании не хватило поля «${key[1]}»`;
  if (/timeout|timed out/i.test(line)) return "Время ожидания ответа истекло";
  if (/\b50\d\b|connection|refused|unreachable/i.test(line)) return "Внешний сервис не ответил";
  if (/ValueError|TypeError|AttributeError|invalid/i.test(line)) return "Задание содержит неверные данные";
  return "Техническая ошибка выполнения задания";
}
