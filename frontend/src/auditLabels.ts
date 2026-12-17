/* Системный журнал по-русски: тип события (`warehouse.written_off`) → «Списание со склада», детали без
   UUID и [object Object]. Код события остаётся мелкой серой строкой под названием (skill erp-screens §1). */

/** Раздел журнала: чип-фильтр шлёт серверу все `prefixes` (совпадение по части кода события). `chipOnly` — быстрый отбор,
    в колонке «Раздел» событие подписано своим разделом. */
export interface AuditModuleDef { label: string; prefixes: string[]; chipOnly?: boolean }

export const AUDIT_MODULES: AuditModuleDef[] = [
  { label: "Заявки", prefixes: ["request.", "requests."] },
  { label: "Закупка", prefixes: ["procurement."] },
  { label: "Запросы КП", prefixes: ["purchasing."] },
  { label: "Приёмка", prefixes: ["receiving.", "grn."] },
  { label: "Склад", prefixes: ["warehouse."] },
  { label: "Комплектация и выдача", prefixes: ["fulfillment."] },
  { label: "Производство", prefixes: ["production."] },
  { label: "ОТК", prefixes: ["production.qc_", "production.defect_"] },
  { label: "Оборудование", prefixes: ["production.instrument_", "production.marking_", "production.equipment"] },
  { label: "Отгрузка", prefixes: ["shipping."] },
  { label: "Техкарты", prefixes: ["techcards."] },
  { label: "Справочники", prefixes: ["references."] },
  { label: "Сотрудники и вход", prefixes: ["identity."] },
  { label: "Вход и выход", prefixes: ["identity.login_", "identity.logout"], chipOnly: true },
];

const EVENT_NAMES: Record<string, string> = {
  "request.created": "Заявка создана",
  "request.deleted": "Заявка удалена",
  "request.cancelled": "Заявка отменена",
  "request.sent_to_procurement": "Заявка передана в закупку",
  "request.resent_to_procurement": "Заявка повторно передана в закупку",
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
  "production.defect_decided": "Решение по браку",
  "production.instrument_registered": "Средство измерения добавлено",
  "production.instrument_serial_assigned": "Присвоен собственный номер СИ",
  "production.instrument_label_queued": "Этикетки СИ поставлены в очередь печати",
  "production.instrument_label_test_printed": "Пробная этикетка СИ из редактора шаблонов",
  "production.calendar_replaced": "Календарь цеха сохранён",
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
  "shipping.ship_rolled_back": "Отгрузка отменена",
  "shipping.stock_lot_received": "Партия без заказа принята",
  "techcards.assembly_draft_created": "Черновик сборки создан",
  "techcards.assembly_draft_finalised": "Черновик сборки оформлен",
  "techcards.assembly_draft_lesson": "Урок по черновику сборки записан",
  "techcards.harness_route_generated": "Маршрут жгута собран",
  "techcards.harness_route_saved": "Маршрут жгута сохранён",
  "techcards.kitset_harness_checkpoint": "Контрольная точка чертежа жгута",
  "techcards.kitset_harness_revision_restored": "Ревизия чертежа жгута восстановлена",
  "techcards.kitset_partner_changed": "Партнёр проекта изменён",
  "techcards.kitset_run_changed": "Тираж проекта изменён",
  "techcards.operation_created": "Операция ТК создана",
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
  "warehouse.vna_identity_removed": "Опознание КСВН убрано",
  "warehouse.vna_identity_verified": "Опознание КСВН подтверждено",
  "warehouse.vna_transferred": "Измерение КСВН передано",
  // Темы очереди фоновых заданий (их показывают «Ошибки фоновых заданий» и «Фоновые процессы»).
  "procurement.autofill_requested": "Автозаполнение строки закупки",
  "notification.requested": "Уведомление",
  "arbiter.trigger": "Задача модулю по проекту",
  "operations.outbox_retried": "Фоновое задание запущено повторно",
};

const DETAIL_LABELS: Record<string, string> = {
  expected_arrival: "ожид. дата",
  previous_expected_arrival: "была ожид. дата",
  actual_arrival: "факт. дата",
  number: "№", factory_number: "заводской №", assembly: "сборка", project: "проект", item_index: "КБ", quantity: "кол-во", grn: "ГРН", from: "откуда", to: "куда",
  storage_location: "место", code: "код", reason: "причина", revision: "ревизия", operations: "операций", warnings: "предупреждений",
  from_status: "было", to_status: "стало", legacy_id: "ID", package: "пакет", kind: "вид", inherited: "из проекта",
  good: "годных", defect: "брак", accepted: "принято", rejected: "отклонено", disposition: "решение",
  act_reference: "акт", reserved: "резерв", shortfall: "недобор", lines: "строк", handout_location: "место выдачи",
  finished_good: "ГП", ordered: "заказано", verdict: "вердикт", inventory_number: "инв. №", operator: "монтажник",
  skills: "компетенций", allowed: "допущено", holidays: "праздников", absences: "отсутствий", shift_start: "смена с",
  shift_finish: "до", effective_seconds: "секунд в смене", transfer_batch: "передаточная партия", max_crew: "людей",
  first_ready: "первая готовность", finish: "окончание", idle_seconds: "простой, с", fields: "поля", pl: "PL", dn: "DN",
  moves: "перемещений", materials: "материалов", inputs: "входов", projects: "проектов", replan: "перепланировать",
  events: "записей", task_number: "задание", performer: "исполнитель", pressed_by: "нажал",
  level: "уровень", access_level: "уровень доступа", shop_worker: "монтажник", site_master: "мастер площадки",
  login: "логин", role: "прежняя роль", changes: "изменения", exceptions: "исключения", levels: "уровни", people: "люди",
  note: "примечание", viewed: "сотрудник",
  act_quantity: "кол-во по акту", location: "место",
  source: "сайт", tls: "сертификат", topic: "задание", attempts: "попыток", error: "ошибка", released: "снято",
  method: "способ", password: "пароль", pin: "PIN", email: "почта", name: "ФИО", department: "отдел", site: "площадка",
  key: "ключ", supplier: "поставщик", suppliers: "поставщиков", auto: "автоматически", received_by: "принял",
  kd_article: "артикул КД", position_name: "позиция", lot_grn: "ГРН партии", lot_package: "пакет партии",
  lot_article: "артикул партии", lot_name: "партия", match_kind: "как найдено", via: "через", order_number: "заказ",
  currency: "валюта", price: "цена", price_with_vat: "цена с НДС", sum: "сумма", first: "с", last: "по", count: "штук",
  file_name: "файл", size: "размер", version: "версия", printer: "принтер", copy_from: "копия с", width_mm: "ширина, мм",
  height_mm: "высота, мм", calibrated: "калибровка", field: "поле", value: "значение", status: "статус",
  defect_number: "брак №", planned_start: "начало по плану", planned_finish: "конец по плану", resized: "изменено",
  dropped: "снято", line: "строка", declined: "отказались", grn_category: "категория ГРН", quality_state: "качество",
  quality_basis: "основание", quality_version: "версия качества", fact_quantity: "кол-во по факту",
  accepted_quantity: "принято, шт", created: "создано", updated: "обновлено", removed: "убрано", cards: "карточек",
  dry_run: "пробный прогон", cells: "ячеек", kept: "оставлено", missing: "не найдено", filled: "заполнено",
  aliases: "синонимов", aliases_added: "синонимов добавлено", aliases_removed: "синонимов убрано", refused: "отказано",
  cables_changed: "кабелей изменено", full_names_changed: "полных имён изменено", rows: "строк", left: "осталось",
  schema_version: "версия схемы", records: "записей", skipped_edited_in_erp: "пропущено (исправлено в ERP)",
  skipped_deleted_in_erp: "пропущено (удалено в ERP)", tab: "вкладка", before: "было", after: "стало", shipment: "отправка",
  assemblies: "сборок", templates: "шаблонов", ops: "операций", mode: "режим", auto_route: "маршрут автомата",
  final_route: "итоговый маршрут", pack_raised: "упаковка поднята", legacy_unit_id: "ID", category: "категория",
  warehouse_grn: "ГРН склада", purpose: "назначение", designation: "обозначение", assigned: "присвоено",
  errors: "ошибок", lots: "партий", warehouse: "склад", site_name: "наименование (сайт)", status_before: "было",
  instrument_ids: "средств измерения", before_carrier: "перевозчик было", after_carrier: "перевозчик стало",
  before_contact: "контакт было", after_contact: "контакт стало", before_phone: "телефон было", after_phone: "телефон стало",
  before_receiver: "получатель было", after_receiver: "получатель стало", before_shipping_point: "адрес отгрузки было",
  after_shipping_point: "адрес отгрузки стало", before_terms: "условия было", after_terms: "условия стало",
  before_upd_type: "тип УПД было", after_upd_type: "тип УПД стало", schema: "схема", total: "всего",
  job_title: "должность", qualification: "квалификация", personnel_number: "таб. №", manager: "руководитель", active: "активен",
};

/* Служебное: ключи клиента и отпечатки входа — для расследований, не для чтения. */
const NOISE_KEYS = new Set(["client_key", "identifier_hash"]);
/* Пароль, PIN, токен, секрет, хеш: значение не показывается никогда — только «изменён» / «задан». */
const SECRET_KEY = /(^|_)(pin|password|token|secret|hash)$/;
function secretWord(key: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  return /(^|_)pin$/.test(key) ? "задан" : "изменён";
}
/* Значения «способа» и пароля словами экрана. */
const WORDS: Record<string, string> = { pin: "PIN", password: "пароль", "сменён": "изменён", "назначен": "назначен" };
const MODE_WORDS: Record<string, string> = { "": "закрыт", none: "закрыт", view: "просмотр", edit: "полный" };

/* Разделы доступов в записях «Доступы уровней/сотрудника» (ключи секций, как в матрице). */
const SECTION_NAMES: Record<string, string> = {
  projects: "Проекты", techcards: "Техкарты проектов", etksizes: "ЭТК: правка размеров", erptctpl: "Шаблоны техкарт",
  tcgen: "Генератор техкарт", erpref: "Справочник", erprefadd: "Справочник: добавление", production: "Планирование и производственный план",
  eqsetup: "Наладка оборудования", myops: "Задания (мои операции)", quality: "ОТК", newrequest: "Оформить заявку",
  myrequests: "Мои заявки", requests: "Заявки", procurement: "Снабжение", receiving: "Приёмка", warehouse: "Склад",
  fulfillment: "Комплектация — набор (резерв)", handout: "Выдача и возвраты со списанием", shipping: "Отгрузка",
  shipping_goods: "Отгрузка — склад", ship_no_upd: "Отгрузка без УПД", scan: "Сканирование документов", print: "Печать документов",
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

/** «warehouse.written_off» → «Списание со склада»; неизвестный тип — «Склад: прочее событие», а код виден строкой ниже. */
export function auditEventName(eventType: string): string {
  return EVENT_NAMES[eventType] ?? `${auditModule(eventType) || "Событие"}: прочее событие`;
}

function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  if (typeof value === "boolean") return value ? "да" : "нет";
  if (typeof value === "string") return UUID.test(value) ? "" : FIELD_LABELS[value] ?? trimNumber(value);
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

/** «changes» — JSON-строка (или объект) вида {поле: [было, стало]}: «площадка: ЦАР → ЖУК»; пустое — ничего. */
function changeText(value: unknown): string {
  let data = value;
  if (typeof data === "string" && data.trim().startsWith("{")) {
    try { data = JSON.parse(data); } catch { return ""; }
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) return shown(data);
  const word = (field: string, item: unknown) => {
    const text = typeof item === "string" ? item : item === null || item === undefined ? "" : String(item);
    if (field in SECTION_NAMES) return MODE_WORDS[text] ?? text;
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

/** Детали события одной строкой: русские подписи, без UUID, служебных id и ключей клиента; ключ без подписи не
    показывается (латиница в журнале — только в маленьком коде события). Строки с UUID-ключом
    (количество по каждой строке) сводятся в «строк: N». */
export function auditDetails(details: Record<string, unknown>): string {
  const entries = Object.entries(details);
  const keyed = entries.filter(([key]) => UUID.test(key)).length;
  // Квитанция повтора (есть отпечаток): её `key` — ключ повтора, как `replay_key` (старые «Готово» очереди резки).
  const replay = "fingerprint" in details;
  const parts = entries
    .filter(([key]) => !HIDDEN_KEY.test(key) && !NOISE_KEYS.has(key) && !UUID.test(key) && !(replay && key === "key"))
    .map(([key, value]) => key === "beyond_tasks" ? ["", beyondTasks(value)] as const : [
      DETAIL_LABELS[key],
      key === "changes" ? changeText(value)
        : LEVEL_KEYS.has(key) && typeof value === "string" ? LEVEL_NAMES[value] ?? shown(value)
        : key === "topic" && typeof value === "string" ? auditEventName(value)
        : SECRET_KEY.test(key) ? secretWord(key, value)
        : key === "method" && typeof value === "string" ? WORDS[value] ?? shown(value)
        : shown(value),
    ] as const)
    .filter(([label, value]) => value && (label !== undefined))
    .map(([label, value]) => label ? `${label}: ${value}` : value);
  if (keyed) parts.push(`строк: ${keyed}`);
  return parts.join(" · ");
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
